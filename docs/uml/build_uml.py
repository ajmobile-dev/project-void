#!/usr/bin/env python3
"""
Builds the UML of Project Void: draw.io files (editable) and SVG images, in docs/uml/.

    python3 docs/uml/build_uml.py

Class members are read from the source with `ast`, and the database tables from memory_schema.json (exported from
PostgreSQL), so the boxes are what the code says. Which classes are shown and how they relate is written below.
Layout: Graphviz `dot`. Colours: Rational Rose, on purpose.

Author: Luther (Claude, Claude Code), 2026-12-01.
"""

import ast
import html
import json
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
LIBS = REPO / "custom_libs"
CREAM, MAROON, BLUE, GREY, NOTE = "#FFFFCC", "#990033", "#E8F0FF", "#F4F4F4", "#FFF3C4"
CH, LH = 6.7, 17            # width of a character, height of a line (12 px font)


# ------------------------------------------------------------------ reading the code
def members(path: str, name: str, fields: int = 7, methods: int = 14) -> list[str]:
    """['field: type', ..., '---', '+ method()', ...] of one class."""
    tree = ast.parse((LIBS / path if not path.startswith("bin/") else REPO / path).read_text())
    cls = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == name)
    f, m = [], []
    for n in cls.body:
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
            f.append(f"{n.target.id}: {ast.unparse(n.annotation)}"[:34])
        elif isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id.isupper():
            f.append(n.targets[0].id)
        elif isinstance(n, ast.FunctionDef) and not n.name.startswith("_"):
            m.append(f"+ {n.name}()")
    cut = lambda x, k: x if len(x) <= k else x[: k - 1] + [f"... {len(x) - k + 1} more"]
    return cut(f, fields) + ["---"] + cut(m, methods)


# ------------------------------------------------------------------ the model of a diagram
class Diagram:
    def __init__(self, key: str, title: str, rankdir: str = "TB", nodesep: float = 0.5, ranksep: float = 0.7, splines: str = "polyline"):
        self.key, self.title, self.nodes, self.edges, self.groups = key, title, {}, [], {}
        self.opt = dict(rankdir=rankdir, nodesep=nodesep, ranksep=ranksep, splines=splines)

    def group(self, gid, label, parent=None):
        self.groups[gid] = (label, parent)
        return self

    def add(self, nid, kind, label, rows=(), group=None, stereo=""):
        lines = label.split("\n")
        w = max(len(x) for x in lines + list(rows) + ([f"«{stereo}»"] if stereo else [])) * CH + 24
        h = (len(lines) + bool(stereo)) * LH + 12
        if kind in ("class", "table"):
            h += sum(6 if r == "---" else LH for r in rows) + 10
        elif kind == "actor":
            w, h = max(70, w), 92
        elif kind in ("usecase", "decision"):
            w, h = w * 1.25, h + (22 if kind == "usecase" else 40)
        elif kind in ("start", "end"):
            w = h = 26
        elif kind == "db":
            h += 24
        elif kind == "cube":
            w, h = w + 16, h + 18
        else:
            h += 8
        self.nodes[nid] = dict(kind=kind, label=label, rows=list(rows), group=group, w=max(w, 26), h=h, stereo=stereo)
        return self

    def cls(self, path, name, group=None, stereo="", **kw):
        return self.add(name, "class", name, members(path, name, **kw), group, stereo)

    def link(self, a, b, label="", kind="assoc"):
        self.edges.append(dict(a=a, b=b, label=label, kind=kind))
        return self

    # ---------------------------------------------------------------- layout
    def layout(self):
        o = [f'digraph g {{ rankdir={self.opt["rankdir"]}; nodesep={self.opt["nodesep"]}; ranksep={self.opt["ranksep"]}; '
             f'splines={self.opt["splines"]}; node [shape=box fixedsize=true label=""]; edge [fontsize=11 fontname="Helvetica"];']

        def emit(gid, ind):
            label, _ = self.groups[gid]
            o.append(f'subgraph "cluster_{gid}" {{ margin=18; label="{label}"; fontsize=13;')
            for g, (_, p) in self.groups.items():
                if p == gid:
                    emit(g, ind + 1)
            for n, d in self.nodes.items():
                if d["group"] == gid:
                    o.append(f'"{n}" [width={d["w"] / 72:.3f} height={d["h"] / 72:.3f}];')
            o.append("}")
        for g, (_, p) in self.groups.items():
            if p is None:
                emit(g, 0)
        for n, d in self.nodes.items():
            if not d["group"]:
                o.append(f'"{n}" [width={d["w"] / 72:.3f} height={d["h"] / 72:.3f}];')
        for i, e in enumerate(self.edges):
            rev = e["kind"] in ("inherit", "realize")       # parents above
            a, b = (e["b"], e["a"]) if rev else (e["a"], e["b"])
            lab = e["label"].replace('"', "'")
            o.append(f'"{a}" -> "{b}" [id="{i}" label="{lab}" dir=none];')
        o.append("}")
        j = json.loads(subprocess.run(["dot", "-Tjson"], input="\n".join(o), text=True, capture_output=True, check=True).stdout)
        x0, y0, x1, y1 = map(float, j["bb"].split(","))
        self.W, self.H = x1 + 40, y1 + 90
        fy = lambda y: self.H - 30 - y
        for ob in j.get("objects", []):
            if ob["name"] in self.nodes:
                x, y = map(float, ob["pos"].split(","))
                d = self.nodes[ob["name"]]
                d["x"], d["y"] = x + 20 - d["w"] / 2, fy(y) - d["h"] / 2
            elif ob["name"].startswith("cluster_") and "bb" in ob:
                a, b, c, d2 = map(float, ob["bb"].split(","))
                self.groups[ob["name"][8:]] += ((a + 20, fy(d2), c - a, d2 - b),)
        for e in j.get("edges", []):
            m = self.edges[int(e["id"])]
            pts = [tuple(map(float, p.split(","))) for p in e["pos"].replace("e,", "").replace("s,", "").split()]
            pts = [(x + 20, fy(y)) for x, y in pts]
            if m["kind"] in ("inherit", "realize"):
                pts = pts[::-1]
            m["pts"] = pts
            if e.get("lp"):
                x, y = map(float, e["lp"].split(","))
                m["lp"] = (x + 20, fy(y))

    # ---------------------------------------------------------------- SVG
    def svg(self) -> str:
        e_ = html.escape
        o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.W:.0f} {self.H:.0f}" width="{self.W:.0f}" height="{self.H:.0f}" '
             'font-family="Helvetica,Arial,sans-serif" font-size="12">', DEFS,
             f'<rect width="100%" height="100%" fill="#FFFFFF"/><text x="20" y="32" font-size="20" font-weight="bold" fill="{MAROON}">{e_(self.title)}</text>']
        depth = lambda g: 0 if self.groups[g][1] is None else 1 + depth(self.groups[g][1])
        for g in sorted(self.groups, key=depth):
            v = self.groups[g]
            if len(v) > 2:
                x, y, w, h = v[2]
                o.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="4" fill="{GREY if depth(g) == 0 else "#FFFFFF"}" '
                         f'stroke="#9A9A9A" stroke-dasharray="{"0" if depth(g) == 0 else "5 3"}"/>'
                         f'<text x="{x + w / 2:.1f}" y="{y + 16:.1f}" text-anchor="middle" font-weight="bold" fill="#444">{e_(v[0])}</text>')
        for m in self.edges:
            p = m.get("pts") or []
            if len(p) < 2:
                continue
            path = f"M{p[0][0]:.1f},{p[0][1]:.1f} " + " ".join(
                f"C{p[i][0]:.1f},{p[i][1]:.1f} {p[i + 1][0]:.1f},{p[i + 1][1]:.1f} {p[i + 2][0]:.1f},{p[i + 2][1]:.1f}" for i in range(1, len(p) - 2, 3))
            dash = ' stroke-dasharray="6 4"' if m["kind"] in ("depend", "realize", "include") else ""
            end = {"inherit": "tri", "realize": "tri", "depend": "open", "include": "open", "flow": "fill", "assoc": "open"}.get(m["kind"])
            start = {"compose": "dia", "aggr": "diao"}.get(m["kind"])
            o.append(f'<path d="{path}" fill="none" stroke="{MAROON}" stroke-width="1.2"{dash}'
                     + (f' marker-end="url(#{end})"' if end else "") + (f' marker-start="url(#{start})"' if start else "") + "/>")
        for n in self.nodes.values():
            o.append(node_svg(n))
        for m in self.edges:
            if m["label"] and m.get("lp"):
                x, y = m["lp"]
                w = len(m["label"]) * 5.9 + 6
                o.append(f'<rect x="{x - w / 2:.1f}" y="{y - 8:.1f}" width="{w:.1f}" height="15" fill="#FFFFFF" opacity="0.9"/>'
                         f'<text x="{x:.1f}" y="{y + 4:.1f}" text-anchor="middle" font-size="11" fill="#333">{e_(m["label"])}</text>')
        return "\n".join(o + ["</svg>"])

    # ---------------------------------------------------------------- draw.io
    def drawio(self) -> str:
        c = [f'<mxCell id="t" value="{q(self.title)}" style="text;html=1;fontSize=20;fontStyle=1;fontColor={MAROON};align=left;" vertex="1" parent="1">'
             f'<mxGeometry x="20" y="10" width="900" height="30" as="geometry"/></mxCell>']
        depth = lambda g: 0 if self.groups[g][1] is None else 1 + depth(self.groups[g][1])
        origin = {}
        for g in sorted(self.groups, key=depth):
            v = self.groups[g]
            if len(v) < 3:
                continue
            x, y, w, h = v[2]
            origin[g] = (x, y)
            px, py = origin.get(v[1], (0, 0))
            c.append(f'<mxCell id="g_{q(g)}" value="{q(v[0])}" style="swimlane;startSize=24;html=1;collapsible=0;fillColor={GREY};strokeColor=#9A9A9A;fontStyle=1;" '
                     f'vertex="1" parent="{"g_" + q(v[1]) if v[1] else "1"}"><mxGeometry x="{x - px:.0f}" y="{y - py:.0f}" width="{w:.0f}" height="{h:.0f}" as="geometry"/></mxCell>')
        for i, n in self.nodes.items():
            px, py = origin.get(n["group"], (0, 0))
            c.append(node_drawio(i, n, n["x"] - px, n["y"] - py, "g_" + q(n["group"]) if n["group"] in origin else "1"))
        st = {"inherit": "endArrow=block;endFill=0;endSize=12;", "realize": "endArrow=block;endFill=0;endSize=12;dashed=1;",
              "compose": "startArrow=diamondThin;startFill=1;startSize=14;endArrow=none;", "aggr": "startArrow=diamondThin;startFill=0;startSize=14;endArrow=none;",
              "depend": "endArrow=open;dashed=1;", "include": "endArrow=open;dashed=1;", "assoc": "endArrow=open;", "flow": "endArrow=block;endFill=1;", "plain": "endArrow=none;"}
        for k, m in enumerate(self.edges):
            c.append(f'<mxCell id="e{k}" value="{q(m["label"])}" style="edgeStyle=orthogonalEdgeStyle;rounded=1;html=1;strokeColor={MAROON};{st[m["kind"]]}" edge="1" '
                     f'source="n_{q(m["a"])}" target="n_{q(m["b"])}" parent="1"><mxGeometry relative="1" as="geometry"/></mxCell>')
        return page(self.title, c)


DEFS = f"""<defs>
<marker id="tri" markerWidth="16" markerHeight="14" refX="14" refY="7" orient="auto"><path d="M1,1 L14,7 L1,13 Z" fill="#fff" stroke="{MAROON}"/></marker>
<marker id="open" markerWidth="12" markerHeight="10" refX="10" refY="5" orient="auto"><path d="M1,1 L10,5 L1,9" fill="none" stroke="{MAROON}"/></marker>
<marker id="fill" markerWidth="12" markerHeight="10" refX="10" refY="5" orient="auto"><path d="M1,1 L10,5 L1,9 Z" fill="{MAROON}"/></marker>
<marker id="dia" markerWidth="18" markerHeight="10" refX="1" refY="5" orient="auto"><path d="M1,5 L8,1 L15,5 L8,9 Z" fill="{MAROON}"/></marker>
<marker id="diao" markerWidth="18" markerHeight="10" refX="1" refY="5" orient="auto"><path d="M1,5 L8,1 L15,5 L8,9 Z" fill="#fff" stroke="{MAROON}"/></marker>
</defs>"""


def q(s) -> str:
    return html.escape(str(s), quote=True).replace("\n", "&lt;br&gt;")


def page(title: str, cells: list[str]) -> str:
    return (f'<diagram name="{q(title)}"><mxGraphModel grid="1" gridSize="10" page="0" adaptiveColors="auto"><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
            + "".join(cells) + "</root></mxGraphModel></diagram>")


def node_svg(n) -> str:
    e, x, y, w, h, k = html.escape, n["x"], n["y"], n["w"], n["h"], n["kind"]
    lines, cx = n["label"].split("\n"), x + w / 2
    fill = {"note": NOTE, "cube": BLUE, "db": BLUE, "component": CREAM}.get(k, CREAM)
    s = f'stroke="{MAROON}" stroke-width="1.2" fill="{fill}"'
    text = lambda ty, t, bold=False, anchor="middle", tx=cx, it=False: (
        f'<text x="{tx:.1f}" y="{ty:.1f}" text-anchor="{anchor}"{" font-weight=" + chr(34) + "bold" + chr(34) if bold else ""}'
        f'{" font-style=" + chr(34) + "italic" + chr(34) if it else ""} fill="#222">{e(t)}</text>')
    mid = lambda off=0: "".join(text(y + h / 2 + off + 4 + (i - (len(lines) - 1) / 2) * LH, t, i == 0 and k in ("cube", "component", "db")) for i, t in enumerate(lines))
    if k in ("class", "table"):
        o, ty = [f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" {s}/>'], y + 16
        if n["stereo"]:
            o.append(text(ty, f'«{n["stereo"]}»', it=True))
            ty += LH
        for t in lines:
            o.append(text(ty, t, True))
            ty += LH
        ty -= 8
        o.append(f'<line x1="{x:.1f}" x2="{x + w:.1f}" y1="{ty:.1f}" y2="{ty:.1f}" stroke="{MAROON}"/>')
        ty += 15
        for r in n["rows"]:
            if r == "---":
                o.append(f'<line x1="{x:.1f}" x2="{x + w:.1f}" y1="{ty - 10:.1f}" y2="{ty - 10:.1f}" stroke="{MAROON}"/>')
                ty += 6
            else:
                o.append(text(ty, r, r.startswith("PK"), "start", x + 8))
                ty += LH
        return "".join(o)
    if k == "actor":
        return (f'<g fill="none" stroke="{MAROON}" stroke-width="1.5"><circle cx="{cx}" cy="{y + 12}" r="9"/><path d="M{cx},{y + 21} v25 m-16,-16 h32 m-16,16 l-13,20 m13,-20 l13,20"/></g>'
                + text(y + 84, n["label"], True))
    if k == "usecase":
        return f'<ellipse cx="{cx:.1f}" cy="{y + h / 2:.1f}" rx="{w / 2:.1f}" ry="{h / 2:.1f}" {s}/>' + mid()
    if k == "decision":
        return f'<path d="M{cx:.1f},{y:.1f} L{x + w:.1f},{y + h / 2:.1f} L{cx:.1f},{y + h:.1f} L{x:.1f},{y + h / 2:.1f} Z" {s}/>' + mid()
    if k == "start":
        return f'<circle cx="{cx:.1f}" cy="{y + h / 2:.1f}" r="11" fill="#222"/>'
    if k == "end":
        return f'<circle cx="{cx:.1f}" cy="{y + h / 2:.1f}" r="12" fill="#fff" stroke="#222"/><circle cx="{cx:.1f}" cy="{y + h / 2:.1f}" r="7" fill="#222"/>'
    if k == "db":
        return (f'<path d="M{x:.1f},{y + 10:.1f} v{h - 20:.1f} a{w / 2:.1f},10 0 0 0 {w:.1f},0 v-{h - 20:.1f} a{w / 2:.1f},10 0 0 0 -{w:.1f},0 a{w / 2:.1f},10 0 0 0 {w:.1f},0" {s}/>' + mid(6))
    if k == "cube":
        return (f'<path d="M{x:.1f},{y + 10:.1f} l12,-10 h{w - 12:.1f} v{h - 10:.1f} l-12,10 h-{w - 12:.1f} Z m0,0 h{w - 12:.1f} l12,-10 m-12,10 v{h - 10:.1f}" {s}/>' + mid(5))
    if k == "component":
        return (f'<rect x="{x + 6:.1f}" y="{y:.1f}" width="{w - 6:.1f}" height="{h:.1f}" {s}/><rect x="{x:.1f}" y="{y + 8:.1f}" width="14" height="8" {s}/>'
                f'<rect x="{x:.1f}" y="{y + h - 16:.1f}" width="14" height="8" {s}/>' + mid())
    if k == "note":
        return f'<path d="M{x:.1f},{y:.1f} h{w - 12:.1f} l12,12 v{h - 12:.1f} h-{w:.1f} Z m{w - 12:.1f},0 v12 h12" stroke="#B79A3B" fill="{NOTE}"/>' + mid()
    return f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{14 if k == "state" else 3}" {s}/>' + mid()


def node_drawio(i, n, x, y, parent) -> str:
    k, base = n["kind"], f"html=1;whiteSpace=wrap;fillColor={CREAM};strokeColor={MAROON};fontColor=#222222;"
    geo = f'<mxGeometry x="{x:.0f}" y="{y:.0f}" width="{n["w"]:.0f}" height="{n["h"]:.0f}" as="geometry"/>'
    value = n["label"]
    if k in ("class", "table"):
        head = (f'<i>«{n["stereo"]}»</i><br>' if n["stereo"] else "") + f"<b>{html.escape(n['label'])}</b>"
        parts, cur = [], []
        for r in n["rows"]:
            if r == "---":
                parts.append(cur)
                cur = []
            else:
                cur.append(html.escape(r))
        parts.append(cur)
        body = "".join('<hr size="1">' + f'<p style="margin:0 0 0 6px">{"<br>".join(p)}</p>' for p in parts)
        value_xml = html.escape(f'<p style="margin:4px 0 0 0;text-align:center">{head}</p>{body}', quote=True)
        style = base + "verticalAlign=top;align=left;overflow=fill;fontSize=12;"
        return f'<mxCell id="n_{q(i)}" value="{value_xml}" style="{style}" vertex="1" parent="{parent}">{geo}</mxCell>'
    style = {"actor": "shape=umlActor;verticalLabelPosition=bottom;verticalAlign=top;" + base, "usecase": "ellipse;" + base, "decision": "rhombus;" + base,
             "start": "ellipse;fillColor=#000000;strokeColor=none;", "end": "ellipse;shape=endState;fillColor=#000000;strokeColor=#000000;",
             "db": "shape=cylinder3;size=10;" + base.replace(CREAM, BLUE), "cube": "shape=cube;size=10;" + base.replace(CREAM, BLUE),
             "component": "shape=component;align=center;" + base, "note": "shape=note;size=12;" + base.replace(CREAM, NOTE), "state": "rounded=1;arcSize=40;" + base}.get(k, "rounded=0;" + base)
    if k == "actor":
        geo = f'<mxGeometry x="{x + n["w"] / 2 - 15:.0f}" y="{y:.0f}" width="30" height="60" as="geometry"/>'
    return f'<mxCell id="n_{q(i)}" value="{q(value)}" style="{style}" vertex="1" parent="{parent}">{geo}</mxCell>'


class Sequence:
    """actors: [(id, label)]; steps: (from, to, text, kind) with kind call | return | self | note | frame | end."""
    STEP, COL = 34, 168

    def __init__(self, key, title, actors, steps):
        self.key, self.title, self.actors, self.steps = key, title, actors, steps

    def layout(self):
        self.x = {a: 90 + i * self.COL for i, (a, _) in enumerate(self.actors)}
        self.W, self.H = 60 + len(self.actors) * self.COL, 150 + len(self.steps) * self.STEP

    def svg(self):
        e, o = html.escape, [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.W} {self.H}" width="{self.W}" height="{self.H}" font-family="Helvetica,Arial,sans-serif" font-size="11.5">',
                             DEFS, f'<rect width="100%" height="100%" fill="#fff"/><text x="20" y="32" font-size="20" font-weight="bold" fill="{MAROON}">{e_t(self.title)}</text>']
        for a, label in self.actors:
            x, ls = self.x[a], label.split("\n")
            o.append(f'<line x1="{x}" x2="{x}" y1="98" y2="{self.H - 20}" stroke="#999" stroke-dasharray="5 4"/><rect x="{x - 72}" y="52" width="144" height="46" fill="{CREAM}" stroke="{MAROON}"/>'
                     + "".join(f'<text x="{x}" y="{72 + (i - (len(ls) - 1) / 2) * 15 + 6:.0f}" text-anchor="middle"{" font-weight=" + chr(34) + "bold" + chr(34) if i == 0 else ""}>{e(t)}</text>' for i, t in enumerate(ls)))
        y, frames = 124, []
        for a, b, t, k in self.steps:
            if k == "frame":
                frames.append((y - 14, t))
            elif k == "end":
                y0, name = frames.pop()
                o.append(f'<rect x="14" y="{y0}" width="{self.W - 28}" height="{y - y0 - 8}" fill="none" stroke="#777"/><path d="M14,{y0} h{len(name) * 6.2 + 16:.0f} v12 l-6,6 h-{len(name) * 6.2 + 10:.0f} Z" fill="#EEE" stroke="#777"/>'
                         f'<text x="20" y="{y0 + 13}" font-weight="bold">{e(name)}</text>')
            elif k == "note":
                o.append(f'<rect x="{self.x[a] + 8}" y="{y - 13}" width="{len(t) * 6.1 + 12:.0f}" height="20" fill="{NOTE}" stroke="#B79A3B"/><text x="{self.x[a] + 14}" y="{y + 1}">{e(t)}</text>')
            elif k == "self":
                x = self.x[a]
                o.append(f'<path d="M{x},{y - 6} h26 v14 h-24" fill="none" stroke="{MAROON}" marker-end="url(#fill)"/><text x="{x + 32}" y="{y + 4}">{e(t)}</text>')
            else:
                x1, x2 = self.x[a], self.x[b]
                o.append(f'<line x1="{x1}" x2="{x2}" y1="{y}" y2="{y}" stroke="{MAROON}"{" stroke-dasharray=" + chr(34) + "5 3" + chr(34) if k == "return" else ""} marker-end="url(#{"open" if k == "return" else "fill"})"/>'
                         f'<text x="{(x1 + x2) / 2}" y="{y - 5}" text-anchor="middle">{e(t)}</text>')
            y += self.STEP
        return "\n".join(o + ["</svg>"])

    def drawio(self):
        c = [f'<mxCell id="t" value="{q(self.title)}" style="text;html=1;fontSize=20;fontStyle=1;fontColor={MAROON};align=left;" vertex="1" parent="1"><mxGeometry x="20" y="10" width="900" height="30" as="geometry"/></mxCell>']
        for a, label in self.actors:
            c.append(f'<mxCell id="n_{a}" value="{q(label)}" style="shape=umlLifeline;perimeter=lifelinePerimeter;size=46;html=1;whiteSpace=wrap;container=0;fillColor={CREAM};strokeColor={MAROON};" vertex="1" parent="1">'
                     f'<mxGeometry x="{self.x[a] - 72}" y="52" width="144" height="{self.H - 72}" as="geometry"/></mxCell>')
        y, frames = 124, []
        for i, (a, b, t, k) in enumerate(self.steps):
            if k == "frame":
                frames.append((y - 14, t))
            elif k == "end":
                y0, name = frames.pop()
                c.append(f'<mxCell id="f{i}" value="{q(name)}" style="shape=umlFrame;html=1;pointerEvents=0;width={len(name) * 7 + 20};height=20;strokeColor=#777777;" vertex="1" parent="1"><mxGeometry x="14" y="{y0}" width="{self.W - 28}" height="{y - y0 - 8}" as="geometry"/></mxCell>')
            elif k == "note":
                c.append(f'<mxCell id="m{i}" value="{q(t)}" style="shape=note;size=8;html=1;fillColor={NOTE};strokeColor=#B79A3B;align=left;spacingLeft=4;" vertex="1" parent="1"><mxGeometry x="{self.x[a] + 8}" y="{y - 13}" width="{len(t) * 6.2 + 14:.0f}" height="22" as="geometry"/></mxCell>')
            else:
                x1, x2 = self.x[a], self.x[b] if k != "self" else self.x[a]
                extra = f'<Array as="points"><mxPoint x="{x1 + 26}" y="{y - 6}"/><mxPoint x="{x1 + 26}" y="{y + 8}"/></Array>' if k == "self" else ""
                y1, y2 = (y - 6, y + 8) if k == "self" else (y, y)
                c.append(f'<mxCell id="m{i}" value="{q(t)}" style="html=1;verticalAlign=bottom;strokeColor={MAROON};{"endArrow=open;dashed=1;" if k == "return" else "endArrow=block;"}{"align=left;spacingLeft=30;" if k == "self" else ""}" edge="1" parent="1">'
                         f'<mxGeometry relative="1" as="geometry"><mxPoint x="{x1}" y="{y1}" as="sourcePoint"/><mxPoint x="{x2}" y="{y2}" as="targetPoint"/>{extra}</mxGeometry></mxCell>')
            y += self.STEP
        return page(self.title, c)


e_t = html.escape


# ------------------------------------------------------------------ the diagrams
def build() -> list:
    out = []

    d = Diagram("01-use-cases", "1  Use cases", "LR", 0.25, 1.4)
    d.group("sys", "Project Void")
    d.add("andy", "actor", "Andy").add("other", "actor", "TV / other people")
    for i, t in [("talk", "Talk and get a\nspoken answer"), ("barge", "Talk over it\n(barge-in)"), ("resume", "Ask what it was\nsaying before"), ("drop", "Drop any file"),
                 ("askdoc", "Ask about a file\nor picture"), ("traits", "Move the trait\nsliders"), ("cam", "Be seen by the camera\n(face ID)"), ("mem", "Be remembered\nacross sessions"),
                 ("tool", "Ask for the time, news,\nweather: tools inside\nspoken turns"), ("ptz", "Turn a home camera\n(pan / tilt, aim)")]:
        d.add(i, "usecase", t, group="sys")
        d.link("andy", i, kind="plain")
    d.link("other", "talk", "heard as Andy today", "depend").link("resume", "barge", "«extend»", "include").link("askdoc", "drop", "«include»", "include")
    out.append(d)

    d = Diagram("02-deployment", "2  Deployment: where everything runs (2026-12-01, late)", "LR", 0.35, 1.3)
    d.group("mobile", "mobile  (ThinkPad P70, Fedora 44, CPU only)").group("zeus", "zeus  (Ubuntu 26.04): the only broker host").group("ec2", "EC2 g7e  (RTX PRO 6000, 96 GB): model only").group("mac", "r-mbp  (MacBook M1 Pro): standby").group("home", "home cameras")
    d.add("v6", "component", "v6_delores_ui.py\nPyQt6 window", group="mobile").add("whisper", "component", "Whisper tiny.en\nspeech to text", group="mobile").add("tts", "component", "Pocket-TTS\nvoice", group="mobile").add("jabra", "cube", "Jabra SPEAK 410\nmic + speaker", group="mobile").add("camtools", "component", "camera_check, thingino_ptz\nload_home_cameras", group="mobile")
    d.add("broker", "component", "void-broker  :3180\nvoid + conversation\ntools in turns, void_time", group="zeus").add("pg", "db", "PostgreSQL 18\nmemory, feeds, os, void", group="zeus").add("et", "component", "void-embed-text :8090\nEmbeddingGemma", group="zeus").add("ev", "component", "void-embed-vision :8091\nSigLIP 2", group="zeus").add("tun", "component", "void-llama-tunnel\n:8080 (ssh, as root)", group="zeus")
    d.add("g", "component", "void-llama-g7e :8080\nGemma 4 12B\nvision, video, audio\n131K x 2 slots", group="ec2").add("lp", "component", "TalkingHeadService :3081\nLivePortrait / Ditto", group="ec2")
    d.add("llama", "component", "llama-server :8080\nGemma 4 E4B q4_0", group="mac")
    d.add("cam1", "cube", "camera-1  (Wyze Cam Pan v1)\nThingino: RTSP, PTZ, SSH", group="home").add("nvr", "cube", "NVR\n4 outdoor cameras (RTSP)", group="home")
    d.link("jabra", "whisper", kind="flow").link("whisper", "v6", kind="flow").link("v6", "tts", kind="flow").link("tts", "jabra", kind="flow").link("v6", "broker", "Pyro5").link("broker", "pg", "SQL").link("broker", "et", "HTTP").link("broker", "ev", "HTTP").link("broker", "tun", "HTTP").link("tun", "g", "ssh tunnel").link("v6", "lp", "Pyro5 (off)", "depend").link("tun", "llama", "rollback", "depend").link("camtools", "cam1", "HTTP ?token=, RTSP").link("camtools", "nvr", "RTSP").link("camtools", "pg", "logins + keys")
    out.append(d)

    d = Diagram("03-components", "3  Components and who depends on whom", "TB", 0.4, 0.8)
    d.group("c", "Client tier: bin/").group("b", "Broker tier: custom_libs/").group("i", "Inference tier")
    for n, t in [("v6", "v6_delores_ui"), ("sp", "speech_player"), ("bi", "barge_in"), ("dl", "drop_lines"), ("stt", "speech2textListener"), ("tts", "tts_server"), ("cam", "_webcam_utils\n_face_utils_v2"), ("cc", "conversation.client")]:
        d.add(n, "component", t, group="c")
    for n, t in [("start", "gemma-server.start\nvoid-server.start"), ("conv", "conversation\n(sessions)"), ("gs", "gemma4_server\ngemma4_DualServer"), ("mb", "memory_bank"), ("afl", "ai_function_lib\n(frozen)"), ("cs", "claude_server"), ("vt", "void_time\n(+ void_time.sql)"), ("ptz", "thingino_ptz")]:
        d.add(n, "component", t, group="b")
    d.add("ls", "component", "llama-server", group="i").add("emb", "component", "embedders", group="i").add("pg", "db", "PostgreSQL\nmemory, feeds, os, void", group="i").add("peg", "component", "pegasus\n(separate services)")
    for a, b in [("v6", "sp"), ("v6", "bi"), ("v6", "dl"), ("v6", "stt"), ("v6", "cam"), ("v6", "cc"), ("sp", "tts"), ("bi", "sp")]:
        d.link(a, b, kind="depend")
    d.link("cc", "conv", "Pyro5").link("start", "conv", "registers", "depend").link("start", "gs", "registers", "depend").link("conv", "gs", "GemmaGateway", "depend").link("conv", "mb", "store + recall", "depend").link("gs", "afl", "loads tools", "depend").link("conv", "gs", "route_tool: tools in turns", "depend").link("conv", "vt", "[now], zones", "depend").link("afl", "vt", "get_the_time", "depend").link("ptz", "pg", "home_rtsp_endpoints").link("gs", "ls", "HTTP").link("mb", "emb", "HTTP").link("mb", "pg", "SQL")
    out.append(d)

    d = Diagram("04-class-conversation", "4  Classes: conversation sessions", "TB", 0.35, 0.7)
    d.cls("conversation/service.py", "ConversationService", stereo="Pyro5 object", methods=20).cls("conversation/registry.py", "SessionRegistry").cls("conversation/session.py", "ConversationSession", methods=22)
    d.cls("conversation/session.py", "Turn", fields=12).cls("conversation/assembler.py", "PromptAssembler").cls("conversation/condense.py", "Condenser").cls("conversation/condense.py", "CancelScope")
    d.cls("conversation/model.py", "SessionRecord").cls("conversation/model.py", "SessionConfig", fields=10).cls("conversation/model.py", "TimelineEntry", fields=14)
    d.cls("conversation/store.py", "IConversationStore", stereo="interface").cls("conversation/store.py", "InMemoryConversationStore", methods=4).cls("conversation/store.py", "JsonlConversationStore", methods=4).cls("conversation/client.py", "ConversationClient")
    d.link("ConversationClient", "ConversationService", "Pyro5").link("ConversationService", "SessionRegistry", "1").link("SessionRegistry", "ConversationSession", "0..*", "compose").link("ConversationSession", "Turn", "0..1 speaking", "compose").link("ConversationSession", "TimelineEntry", "0..* timeline", "compose").link("ConversationSession", "PromptAssembler").link("ConversationSession", "Condenser").link("Turn", "CancelScope", "1", "compose").link("ConversationSession", "SessionRecord", "1", "compose").link("SessionRecord", "SessionConfig", "1", "compose").link("ConversationSession", "IConversationStore").link("InMemoryConversationStore", "IConversationStore", "", "realize").link("JsonlConversationStore", "IConversationStore", "", "realize")
    out.append(d)

    d = Diagram("05-class-inference", "5  Classes: inference gateways and servers", "TB", 0.4, 0.8)
    d.cls("conversation/gateway.py", "IInferenceGateway", stereo="interface").cls("conversation/gateway.py", "IStreamHandle", stereo="interface").cls("conversation/gateway.py", "GemmaGateway").cls("conversation/gateway.py", "_GemmaStream").cls("conversation/dual_gateway.py", "DualGateway")
    d.cls("gemma4_server.py", "Gemma4Server", stereo="Pyro5 object", methods=30).cls("gemma4_server.py", "LlamaServerClient").cls("gemma4_server.py", "TokenBudgetConfig", fields=10).cls("gemma4_server.py", "ContextBankItem").cls("gemma4_DualServer.py", "Gemma4DualServer").cls("claude_server.py", "ClaudeServer", stereo="same interface", methods=8)
    d.link("GemmaGateway", "IInferenceGateway", "", "realize").link("DualGateway", "GemmaGateway", "", "inherit").link("_GemmaStream", "IStreamHandle", "", "realize").link("GemmaGateway", "_GemmaStream", "creates", "depend").link("GemmaGateway", "Gemma4Server", "adapts").link("DualGateway", "Gemma4DualServer", "adapts").link("Gemma4DualServer", "Gemma4Server", "", "inherit").link("Gemma4Server", "LlamaServerClient", "1", "compose").link("Gemma4Server", "TokenBudgetConfig", "1", "compose").link("Gemma4Server", "ContextBankItem", "0..*", "compose")
    out.append(d)

    d = Diagram("06-class-memory", "6  Classes: long-term memory", "TB", 0.4, 0.8)
    d.cls("memory_bank/bank.py", "BankIndexer").cls("memory_bank/bank.py", "MemoryBank", methods=18).cls("memory_bank/bank.py", "Memory", fields=14).cls("memory_bank/store.py", "PostgresConversationStore", methods=18).cls("memory_bank/writer.py", "AsyncWriter").cls("memory_bank/db.py", "Database").cls("memory_bank/provenance.py", "ModelRegistry")
    d.cls("memory_bank/bank.py", "ITextEmbedder", stereo="interface").cls("memory_bank/bank.py", "IVisionEmbedder", stereo="interface").cls("memory_bank/embedders.py", "TextEmbedder").cls("memory_bank/embedders.py", "VisionEmbedder").add("IConversationStore", "class", "IConversationStore", ["---", "see diagram 4"], stereo="interface").add("MemoryIndexer", "class", "MemoryIndexer", ["---", "same role, in memory"])
    d.link("BankIndexer", "MemoryBank", "1").link("MemoryBank", "PostgresConversationStore", "1", "compose").link("MemoryBank", "Database", "1", "compose").link("MemoryBank", "ModelRegistry", "1", "compose").link("PostgresConversationStore", "AsyncWriter", "0..1").link("PostgresConversationStore", "IConversationStore", "", "realize").link("TextEmbedder", "ITextEmbedder", "", "realize").link("VisionEmbedder", "IVisionEmbedder", "", "realize").link("MemoryBank", "ITextEmbedder").link("MemoryBank", "IVisionEmbedder").link("MemoryBank", "Memory", "recalls", "depend").link("BankIndexer", "MemoryIndexer", "duck-types", "depend")
    out.append(d)

    d = Diagram("07-class-client", "7  Classes: the v6 client", "TB", 0.4, 0.8)
    d.cls("bin/v6_delores_ui.py", "UIModelClient", methods=22).cls("bin/v6_delores_ui.py", "WebcamWidget").cls("bin/v6_delores_ui.py", "AvatarViewportWidget").cls("bin/v6_delores_ui.py", "DropAreaWidget").cls("bin/v6_delores_ui.py", "SceneFaceIDService").cls("speech_player.py", "SpeechPlayer").cls("barge_in.py", "BargeIn").cls("barge_in.py", "BargeInDetector").cls("drop_lines.py", "DropLines").cls("tts_server.py", "TTSServer").cls("conversation/client.py", "ConversationClient").cls("speech2textListener.py", "SentenceIsolatedTranscriber").add("QMainWindow", "class", "QMainWindow", ["---", "PyQt6"])
    d.link("UIModelClient", "QMainWindow", "", "inherit").link("UIModelClient", "WebcamWidget", "1", "compose").link("UIModelClient", "AvatarViewportWidget", "1", "compose").link("UIModelClient", "DropAreaWidget", "1", "compose").link("UIModelClient", "SpeechPlayer", "1", "compose").link("UIModelClient", "BargeIn", "0..1", "compose").link("UIModelClient", "DropLines", "1", "compose").link("BargeIn", "BargeInDetector", "1", "compose").link("BargeIn", "SpeechPlayer", "ducks, stops").link("SpeechPlayer", "TTSServer").link("UIModelClient", "ConversationClient", "module global").link("SentenceIsolatedTranscriber", "UIModelClient", "process(text)").link("UIModelClient", "SceneFaceIDService", "module global")
    out.append(d)

    out.append(Sequence("08-seq-voice", "8  Sequence: a spoken turn, and talking over it", [("a", "Andy"), ("w", "Whisper"), ("u", "v6\nUIModelClient"), ("p", "SpeechPlayer\n+ BargeIn"), ("c", "Conversation\nClient"), ("s", "Conversation\nSession"), ("l", "llama-server"), ("d", "PostgreSQL")], [
        ("a", "w", "speaks", "call"), ("w", "u", "process(text)", "call"), ("u", "u", "take turn_lock", "self"), ("u", "p", "speak(reply)", "call"), ("p", "c", "sentences()", "call"), ("c", "s", "submit_text", "call"), ("s", "d", "utterance, PENDING reply", "call"),
        ("s", "c", "turn_started", "return"),
        ("", "", "opt  tools_in_turns = auto", "frame"), ("s", "l", "route: which tool, if any?", "call"), ("l", "s", "tool + arguments, or none", "return"), ("s", "s", "run it (ai_function_lib)", "self"), ("s", "d", "TOOL_CALL, TOOL_RESULT", "call"), ("", "", "", "end"),
        ("s", "s", "wait for image (image_wait_s), recall", "self"), ("s", "l", "stream", "call"), ("l", "s", "tokens", "return"), ("s", "c", "sentence", "return"), ("c", "p", "sentence", "return"), ("p", "a", "voice, sentence on screen", "call"),
        ("", "", "alt  Andy talks over it", "frame"), ("a", "p", "speech, louder than the bar", "call"), ("p", "p", "duck, then stop()", "self"), ("p", "c", "interrupt(spoken words)", "call"), ("c", "s", "interrupt", "call"), ("s", "d", "INTERRUPTED: text = heard, unspoken = rest", "call"), ("", "", "", "end"),
        ("s", "d", "otherwise COMMITTED, finish_reason", "call"), ("u", "u", "release turn_lock", "self")]))

    out.append(Sequence("09-seq-drop", "9  Sequence: a dropped file", [("a", "Andy"), ("u", "v6\n_on_files_dropped"), ("j", "DropLines"), ("p", "SpeechPlayer"), ("c", "Conversation\nClient"), ("s", "Conversation\nSession"), ("m", "MemoryBank")], [
        ("a", "u", "drops a file", "call"), ("u", "u", "sniff() if the name has no type", "self"), ("u", "j", "pick(name, size, mood)", "call"), ("j", "u", "line", "return"), ("u", "a", "line on screen, at once", "call"), ("u", "p", "_speak_line, after any reply", "call"), ("p", "a", "line spoken (never stored)", "call"),
        ("u", "c", "document() or image()", "call"), ("c", "s", "submit_document / submit_image", "call"), ("", "", "alt  fits the Context Bank", "frame"), ("s", "s", "entry + summary, kept off the screen", "self"), ("", "", "", "end"), ("", "", "alt  too big", "frame"), ("s", "m", "remember_document (chunks, vectors)", "call"), ("u", "a", "a 'big' line too", "call"), ("", "", "", "end")]))

    out.append(Sequence("10-seq-image", "10  Sequence: asking about a picture that is still being looked at", [("u", "v6"), ("s", "Conversation\nSession"), ("pl", "perceiving\nlane"), ("sl", "speaking\nlane"), ("l", "llama-server")], [
        ("u", "s", "submit_image", "call"), ("s", "pl", "NOTICE 'Andy shared an image.'", "call"), ("pl", "l", "describe", "call"), ("u", "s", "submit_text 'what is it?'", "call"), ("s", "sl", "turn_started", "call"), ("sl", "sl", "_wait_for_image: loop on the condition", "self"), ("l", "pl", "description", "return"), ("pl", "sl", "PERCEPTION, notify_all", "call"), ("sl", "l", "prompt includes the description", "call"), ("l", "sl", "answer", "return"), ("sl", "sl", "after image_wait_s: told it has not seen it yet", "self")]))

    d = Diagram("11-state-reply", "11  States: a reply, and the barge-in detector", "LR", 0.4, 0.9)
    d.group("r", "A reply (TimelineEntry)").group("b", "BargeInDetector, while Void speaks")
    d.add("s0", "start", "", group="r").add("P", "state", "PENDING", group="r").add("C", "state", "COMMITTED", group="r").add("I", "state", "INTERRUPTED\nunspoken kept", group="r").add("F", "state", "FAILED\nnever shown to the model", group="r").add("R", "state", "was_revisited\n= true", group="r")
    d.link("s0", "P", "turn starts", "flow").link("P", "C", "finished", "flow").link("P", "I", "interrupt", "flow").link("P", "F", "error, timeout", "flow").link("C", "I", "cut while being spoken", "flow").link("I", "R", "says the rest", "flow").link("R", "I", "cut again first", "flow")
    d.add("s1", "start", "", group="b").add("L", "state", "Listening", group="b").add("D", "state", "Ducked\n(voice lowered)", group="b").add("S", "state", "Stopped", group="b")
    d.link("s1", "L", "", "flow").link("L", "D", "loud, speech-like", "flow").link("D", "L", "it was nothing", "flow").link("D", "S", "still speech", "flow").link("S", "L", "next reply", "flow")
    out.append(d)

    d = Diagram("12-activity-turn", "12  Activity: ConversationSession.speak()", "TB", 0.5, 0.45)
    d.add("s", "start", "").add("lane", "act", "take the speaking lane").add("e", "act", "store the utterance and a PENDING reply").add("st", "act", "emit turn_started").add("big", "decision", "message too\nbig?").add("cond", "act", "condense it").add("tools", "decision", "tools_in_turns\n= auto?").add("route", "act", "route once; run the tool;\nrecord TOOL_CALL, TOOL_RESULT").add("img", "decision", "image being\nlooked at?").add("wait", "act", "wait, image_wait_s at most").add("pr", "act", "recall + assemble + trim prompt").add("str", "act", "stream from the model,\nemit sentences").add("emp", "decision", "said\nanything?").add("again", "decision", "first try?").add("ok", "act", "COMMITTED").add("end", "end", "").add("n", "note", "Interrupt, deadline or a client\nthat left can end it at any step")
    d.link("s", "lane", "", "flow").link("lane", "e", "", "flow").link("e", "st", "", "flow").link("st", "big", "", "flow").link("big", "cond", "yes", "flow").link("big", "tools", "no", "flow").link("cond", "tools", "", "flow").link("tools", "route", "yes", "flow").link("tools", "img", "no", "flow").link("route", "img", "", "flow").link("img", "wait", "yes", "flow").link("img", "pr", "no", "flow").link("wait", "pr", "", "flow").link("pr", "str", "", "flow").link("str", "emp", "", "flow").link("emp", "ok", "yes", "flow").link("emp", "again", "no", "flow").link("again", "str", "yes: once more", "flow").link("again", "ok", "no: empty, with reason", "flow").link("ok", "end", "", "flow").link("n", "str", "", "plain")
    out.append(d)

    sch = json.loads((HERE / "memory_schema.json").read_text())
    pk, fk = {tuple(x) for x in sch["pk"]}, sch["fk"]
    d = Diagram("13-er-memory", "13  Entities: PostgreSQL schema memory (void on zeus)", "LR", 0.3, 1.1)
    fks = {(a.split(".")[-1], c) for a, c, _ in fk}
    tables = {}
    for t, col, typ, null in sch["columns"]:
        tables.setdefault(t, []).append(f'{"PK " if (t, col) in pk else "FK " if (t, col) in fks else ""}{col}: {typ}{"?" if null == "YES" else ""}')
    for t, rows in tables.items():
        d.add(t, "table", t, rows if len(rows) <= 22 else rows[:21] + [f"... {len(rows) - 21} more"])
    for a, col, b in fk:
        d.link(a.split(".")[-1], b.split(".")[-1], col)
    out.append(d)

    d = Diagram("14-class-time-cameras", "14  Classes: local time, and the home cameras", "TB", 0.4, 0.8)
    d.cls("void_time.py", "Clock", methods=8).cls("thingino_ptz.py", "ThinginoPTZ", methods=18)
    d.add("assembler", "class", "PromptAssembler", ["---", "see diagram 4", "[now ...], message times"]).add("timing", "class", "timing_utils", ["---", "get_llm_readable_timestamp_cleaned()", "time tool, v6 persona"]).add("sql", "table", "void.user_now()", ["zone, clock, online, offset_s", "void.now_for_llm()", "PL/Python, same rules"])
    d.add("cams", "table", "feeds.home_rtsp_endpoints", ["PK name: text", "url: text?", "api_key: text?", "invert_tilt: bool"]).add("fw", "class", "Thingino web API", ["---", "/x/json-motor.cgi", "/x/json-motor-params.cgi", "/x/ch0.jpg, /x/ch1.jpg"], stereo="camera")
    d.link("assembler", "Clock", "timestamp(wait=False)", "depend").link("timing", "Clock", "now_for_llm()", "depend").link("sql", "Clock", "same rules", "depend").link("ThinginoPTZ", "cams", "from_db(name)").link("ThinginoPTZ", "fw", "HTTP ?token=")
    out.append(d)
    return out


def main():
    pages = []
    for d in build():
        d.layout()
        (HERE / f"{d.key}.svg").write_text(d.svg())
        pages.append(d.drawio())
        print(d.key, f"{d.W:.0f} x {d.H:.0f}")
    (HERE / "project-void.drawio").write_text('<mxfile host="build_uml.py">' + "".join(pages) + "</mxfile>")


if __name__ == "__main__":
    main()
