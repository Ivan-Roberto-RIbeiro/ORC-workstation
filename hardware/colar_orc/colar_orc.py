"""Rascunho paramétrico do colar do ORC para o FreeCAD (dimensões em mm).

Executar dentro do FreeCAD. Gera o documento ``ColarORC`` com três peças
imprimíveis (corpo, tampa da caixa e tampa do microfone), salva o ``.FCStd``
e exporta um STL por peça em ``OUT_DIR``. Origem no centro do pescoço,
frente em -Y, nuca em +Y, Z para cima.
"""

import math

import FreeCAD as App
import Mesh
import Part

OUT_DIR = r"C:\ORC-workstation\hardware\colar_orc"
V = App.Vector

NECK_A, NECK_B = 62.5, 57.5  # semieixos internos: perímetro de ~377 mm
BAND_T, BAND_H = 5.0, 15.0
GAP_FROM, GAP_TO = 220.0, 270.0  # abertura para vestir, em graus

BELL_D, BELL_L = 32.0, 13.0
CUP_D, CUP_DEPTH = 26.0, 5.0
PORT_D = 2.0
POCKET_W, POCKET_H, POCKET_DEPTH = 14.0, 10.0, 5.0  # plaquinha do microfone

BOX_IN_W, BOX_IN_D, BOX_IN_H = 110.0, 30.0, 75.0  # estimativa da Audio DK
WALL = 2.0
BOX_Z = -25.0  # caixa deslocada para baixo, longe do occipital
LID_CLEARANCE = 0.3


def prism(a, b, z0, height):
    """Retorna um cilindro elíptico centrado no eixo Z."""
    edge = Part.Ellipse(V(0, 0, 0), a, b).toShape()
    face = Part.Face(Part.Wire([edge]))
    face.translate(V(0, 0, z0))
    return face.extrude(V(0, 0, height))


def block(x, y, z, w, d, h):
    """Retorna uma caixa centrada em X e Z, começando em ``y``."""
    return Part.makeBox(w, d, h, V(x - w / 2, y, z - h / 2))


def y_cylinder(diameter, y, length, x=0.0, z=0.0):
    """Retorna um cilindro com eixo em +Y."""
    return Part.makeCylinder(diameter / 2, length, V(x, y, z), V(0, 1, 0))


neck = prism(NECK_A, NECK_B, -100, 200)

band = prism(NECK_A + BAND_T, NECK_B + BAND_T, -BAND_H / 2, BAND_H).cut(neck)
angles = [GAP_FROM + i * (GAP_TO - GAP_FROM) / 10 for i in range(11)]
points = [V(0, 0, -20)] + [
    V(200 * math.cos(math.radians(t)), 200 * math.sin(math.radians(t)), -20)
    for t in angles
]
points.append(points[0])
band = band.cut(Part.Face(Part.makePolygon(points)).extrude(V(0, 0, 40)))

# Canal do fio na face externa, do microfone até a caixa (lado direito).
groove = prism(NECK_A + BAND_T + 1, NECK_B + BAND_T + 1, -1.6, 3.2).cut(
    prism(NECK_A + BAND_T - 2, NECK_B + BAND_T - 2, -1.6, 3.2)
)
groove = groove.common(Part.makeBox(100, 200, 10, V(0, -100, -5)))

box_y = NECK_B + 1.0
box_w, box_d, box_h = BOX_IN_W + 2 * WALL, BOX_IN_D + WALL, BOX_IN_H + 2 * WALL
box = block(0, box_y, BOX_Z, box_w, box_d + WALL, box_h)
cavity = block(0, box_y + WALL + 2, BOX_Z, BOX_IN_W, box_d, BOX_IN_H)
usb = block(0, box_y + 12, BOX_Z - box_h / 2 + 1, 16, 10, 8)
sides = [
    block(s * box_w / 2, box_y + 12, BOX_Z + 15, 10, 8, 8) for s in (-1, 1)
]

bell_y = -(NECK_B + BELL_L)
# A campânula encosta no pescoço pela face +Y (y = -NECK_B).
bell = y_cylinder(BELL_D, -NECK_B - BELL_L, BELL_L)
cup = Part.makeCone(
    PORT_D / 2 + 1,
    CUP_D / 2,
    CUP_DEPTH,
    V(0, -NECK_B - CUP_DEPTH, 0),
    V(0, 1, 0),
)
port = y_cylinder(PORT_D, -NECK_B - 9, 5)
pocket = block(0, bell_y, 0, POCKET_W, POCKET_DEPTH, POCKET_H)
# Passagem em "L": sai do alojamento e desce ao canal sem romper a campânula.
wire = block(10.5, bell_y + 1, 0, 9, 4, 3.2).fuse(
    block(12, bell_y + 4, 0, 6, 7, 3.2)
)

body = band.fuse([box, bell]).cut(neck.cut(bell))
for tool in (groove, cavity, usb, *sides, cup, port, pocket, wire):
    body = body.cut(tool)
body = body.cut(block(0, box_y - 4, 0, 8, 10, 3.2)).removeSplitter()

lid_y = box_y + box_d + WALL
lid = block(0, lid_y, BOX_Z, box_w, WALL, box_h)
lip = block(
    0, lid_y - 3, BOX_Z, BOX_IN_W - 2 * LID_CLEARANCE, 3,
    BOX_IN_H - 2 * LID_CLEARANCE,
).cut(block(0, lid_y - 3, BOX_Z, BOX_IN_W - 4, 3, BOX_IN_H - 4))
lid = lid.fuse(lip).removeSplitter()

mic_lid = block(0, bell_y - 1.5, 0, POCKET_W + 4, 1.5, POCKET_H + 4).fuse(
    block(
        0, bell_y, 0, POCKET_W - 2 * LID_CLEARANCE, 1.5,
        POCKET_H - 2 * LID_CLEARANCE,
    )
).removeSplitter()

if "ColarORC" in App.listDocuments():
    App.closeDocument("ColarORC")
doc = App.newDocument("ColarORC")
for name, shape in (
    ("Corpo", body), ("TampaCaixa", lid), ("TampaMicrofone", mic_lid)
):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
doc.recompute()
for obj in doc.Objects:
    shape = obj.Shape
    box_ = shape.BoundBox
    print(
        obj.Name, "valido", shape.isValid(), "solidos", len(shape.Solids),
        "cm3 %.1f" % (shape.Volume / 1000),
        "mm %.1f x %.1f x %.1f" % (box_.XLength, box_.YLength, box_.ZLength),
    )
    Mesh.export([obj], OUT_DIR + "\\" + obj.Name + ".stl")
doc.saveAs(OUT_DIR + r"\colar_orc.FCStd")
