"""Damaged or unusual library files must never stop the workstation from starting.

Covers the fitting library store, legacy prescription import and application
service assembly with files written directly to a temporary directory.
"""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tiresias_workstation.adapters.json_prescription_store import JsonPrescriptionStore, artifact_to_dict
from tiresias_workstation.adapters.library_store import LibraryStore, entry_to_dict
from tiresias_workstation.application.default_prescriptions import create_default_prescription_services
from tiresias_workstation.application.fitting_library import FittingLibrary
from test_fitting_library import FittingLibraryTest


class _LibraryFixture(unittest.TestCase):
    """Provide a temporary root and one saved compiled artifact to import."""

    def setUp(self) -> None:
        """Build a library with a compiled fitting reused by every test."""
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.root = Path(self._directory.name)
        helper = FittingLibraryTest("test_legacy_import_is_idempotent_and_does_not_restore_deleted_objects")
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        _audio, _target, compiled = helper.make_compiled()
        self.artifact = compiled.value.artifact
        self.source_library = helper.library
        self.audio = helper.library.duplicate(helper.library.get("audiograms", "N1"), "A")

    def custom(self, library: FittingLibrary, kind: str) -> list:
        """Return the user-created objects of one kind."""
        return [entry for entry in library.list(kind) if not entry.read_only]


class DamagedLibraryFileTest(_LibraryFixture):
    """One bad file is skipped; every other object stays available."""

    def test_any_damaged_file_is_skipped_by_list(self) -> None:
        """Valid JSON of the wrong shape, bad encoding or absurd values do not raise."""
        store = LibraryStore(self.root / "library")
        library = FittingLibrary(store, ())
        good = library.save("audiograms", "Good", self.audio.value)
        entry = entry_to_dict(good)
        cases = {
            "empty": b"",
            "truncated": json.dumps(entry)[:50].encode(),
            "list": b"[]",
            "null": b"null",
            "string": b'"x"',
            "number": b"1",
            "bad_utf8": b"\xff\xfe\x00",
            "value_list": json.dumps({**entry, "item_id": "value_list", "value": []}).encode(),
            "revision_text": json.dumps({**entry, "item_id": "revision_text", "revision": "2"}).encode(),
            "huge_int": json.dumps({**entry, "item_id": "huge_int"}).replace("250.0", "1" + "0" * 400).encode(),
            "deep": b"[" * 100000 + b"]" * 100000,
            "name_number": json.dumps({**entry, "item_id": "name_number", "name": 5}).encode(),
        }
        folder = self.root / "library" / "audiograms"
        for name, content in cases.items():
            with self.subTest(name):
                path = folder / f"{name}.json"
                path.write_bytes(content)
                try:
                    names = [e.name for e in library.list("audiograms") if not e.read_only]
                    self.assertEqual(names, ["Good"])
                    with self.assertRaises(ValueError):
                        store.get("audiograms", name)
                finally:
                    path.unlink()

    def test_startup_survives_damaged_library_and_legacy_files(self) -> None:
        """Service assembly works with a bad library object and bad legacy prescriptions."""
        folder = self.root / "library" / "audiograms"
        folder.mkdir(parents=True)
        (folder / "zz.json").write_text("[]", encoding="utf-8")
        (self.root / "legacy_list.json").write_text("[]", encoding="utf-8")
        (self.root / "legacy_deep.json").write_text("[" * 100000, encoding="utf-8")
        huge = json.dumps(artifact_to_dict(self.artifact)).replace("250.0", "1" + "0" * 400, 1)
        (self.root / "legacy_huge.json").write_text(huge, encoding="utf-8")
        workbench, _catalog = create_default_prescription_services(self.root)
        self.assertTrue(workbench.library.list("audiograms"))


class LegacyImportTest(_LibraryFixture):
    """Old generated prescriptions are imported once, whatever their names."""

    def test_long_legacy_name_imports_with_shortened_derived_names(self) -> None:
        """A 95-character name plus " audiogram" no longer exceeds the 100-character limit."""
        long_name = "N" * 95
        value = artifact_to_dict(self.artifact)
        value["name"] = long_name
        value["dsp_parameters"]["display_name"] = long_name
        (self.root / f"{self.artifact.artifact_id}.json").write_text(json.dumps(value), encoding="utf-8")
        for _ in range(2):
            workbench, _catalog = create_default_prescription_services(self.root)
        library = workbench.library
        compiled = library.get("compiled", self.artifact.artifact_id)
        self.assertEqual(compiled.name, long_name)
        for kind in ("audiograms", "targets"):
            names = [entry.name for entry in self.custom(library, kind)]
            self.assertEqual(len(names), 1, kind)
            self.assertLessEqual(len(names[0]), 100)

    def test_name_over_limit_is_shortened_everywhere(self) -> None:
        """Even the compiled object gets a valid name when the legacy one is too long."""
        long_name = "M" * 140
        artifact = replace(self.artifact, name=long_name,
                           prescription=replace(self.artifact.prescription, display_name=long_name))
        library = FittingLibrary(LibraryStore(self.root / "library"), ())
        library.import_legacy(artifact)
        compiled = library.get("compiled", artifact.artifact_id)
        self.assertLessEqual(len(compiled.name), 100)
        # Only the names change; every DSP value is the legacy one.
        self.assertEqual(compiled.value.artifact.prescription,
                         replace(artifact.prescription, display_name=compiled.name))

    def test_interrupted_import_does_not_duplicate_objects(self) -> None:
        """A failure after the audiogram and target were saved leaves no duplicates on retry."""
        JsonPrescriptionStore(self.root).save(self.artifact)
        real_save = LibraryStore.save

        def fail_compiled(store, entry):
            if entry.kind == "compiled":
                raise OSError(28, "No space left on device")
            real_save(store, entry)

        for _ in range(3):
            with patch.object(LibraryStore, "save", fail_compiled):
                create_default_prescription_services(self.root)
        workbench, _catalog = create_default_prescription_services(self.root)
        library = workbench.library
        self.assertEqual(len(self.custom(library, "audiograms")), 1)
        self.assertEqual(len(self.custom(library, "targets")), 1)
        self.assertEqual(library.get("compiled", self.artifact.artifact_id).value.artifact, self.artifact)

    def test_failed_import_does_not_block_startup(self) -> None:
        """An import error is logged and retried later instead of stopping the app."""
        JsonPrescriptionStore(self.root).save(self.artifact)
        with patch.object(FittingLibrary, "import_legacy", side_effect=RuntimeError("boom")):
            workbench, _catalog = create_default_prescription_services(self.root)
        self.assertTrue(workbench.library.list("calibrations"))


class ConcurrentSaveTest(_LibraryFixture):
    """Two writers never share a temporary file name."""

    def test_saves_use_distinct_temporary_files(self) -> None:
        """Each save writes its own temporary file before replacing the object."""
        library = FittingLibrary(LibraryStore(self.root / "library"), ())
        entry = library.save("audiograms", "Shared", self.audio.value)
        seen = []
        original = Path.write_text

        def record(path, *args, **kwargs):
            seen.append(path.name)
            return original(path, *args, **kwargs)

        with patch.object(Path, "write_text", record):
            library.save("audiograms", "Shared 2", self.audio.value, item_id=entry.item_id)
            library.save("audiograms", "Shared 3", self.audio.value, item_id=entry.item_id)
        self.assertEqual(len(set(seen)), 2, seen)
        self.assertEqual(library.get("audiograms", entry.item_id).name, "Shared 3")


if __name__ == "__main__":
    unittest.main()
