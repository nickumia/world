"""Turns the email's sections into HTML and plain text.

Email clients (Gmail above all) drop <style> blocks, flexbox and most modern
CSS, so everything here is tables and inline styles.

A section is {"title", "how" (how to read it, optional), "blocks"}.
Blocks are dicts with a "t" (type):
  card    {"title", "when": (label, tone), "sub", "blocks"}   a white box (one game, one draw)
  draw    {"label", "numbers", "special", "digits", "marks", "special_mark", "pick"}
          numbers as lottery balls; marks[i] fills ball i green (we got it right),
          pick draws them with a green outline (our picks);
          special = (name, number, colour) for the red ball or Fireball
  chips   {"label", "help", "items": [(number, caption)], "colour"}
  table   {"head": [...], "rows": [[...]], "right": {column indexes}}
  bars    {"label", "items": [(name, percent)]}
  tiles   {"items": [(big, label, help)]}
  help    {"text"}
  label   {"text"}                               a bold line
  notes   {"label", "items": [(number or None, text, colour)], "digits"}
          small balls, each with a line of text (why we picked it)
  rule    {}                                     a dashed divider
Sections may have "when": (label, tone), a date tag under the title; tone is
"past", "today" or "ahead".
"""
from html import escape as e

INK = "#1f2328"
MUTED = "#5b616b"
LINE = "#dcdcd6"
GREEN = "#2f6f4f"
RED = "#c8102e"
ORANGE = "#e8590c"
FONT = "-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif"


BLUE = "#1f5fa8"
# Date labels: grey for what happened, green for today, blue for what's coming.
TONES = {"past": ("#e9e9e4", INK), "today": ("#dcefe3", GREEN), "ahead": ("#e1ebf7", BLUE)}


def tag(label, tone):
    fill, ink = TONES[tone]
    return (f'<span style="display:inline-block;background:{fill};color:{ink};border-radius:6px;'
            f'padding:2px 8px;font-size:13px;font-weight:700;white-space:nowrap">{e(label)}</span>')


def ball(n, colour=None, digits=False, size=34, hit=False, pick=False):
    """A lottery ball. hit: filled green (we got it right). pick: green
    outline (one of our picks)."""
    text = str(n) if digits else f"{n:02d}"
    if hit:
        fill, ink, edge = GREEN, "#fff", GREEN
    elif pick and not colour:
        fill, ink, edge = "#fff", GREEN, GREEN
    elif colour:
        fill, ink, edge = colour, "#fff", colour
    else:
        fill, ink, edge = "#fff", INK, INK
    return (f'<td style="padding:0 6px 6px 0"><div style="width:{size}px;height:{size}px;line-height:{size}px;'
            f'border-radius:50%;background:{fill};color:{ink};border:2px solid {edge};text-align:center;'
            f'font-weight:700">{e(text)}</div></td>')


def _row(cells):
    return f'<table role="presentation" cellpadding="0" cellspacing="0"><tr>{"".join(cells)}</tr></table>'


def _label(text, help_text=None):
    out = f'<div style="font-weight:600;font-size:15px;margin:14px 0 2px">{e(text)}</div>'
    if help_text:
        out += f'<div style="color:{MUTED};font-size:13px;margin:0 0 6px">{e(help_text)}</div>'
    return out


def _html_block(b):
    t = b["t"]
    if t == "help":
        return f'<div style="color:{MUTED};font-size:13px;margin:6px 0">{e(b["text"])}</div>'
    if t == "label":
        return _label(b["text"])
    if t == "notes":
        rows = []
        for n, text, colour in b["items"]:
            mark = (f'<table role="presentation" cellpadding="0" cellspacing="0"><tr>'
                    f'{ball(n, colour, digits=b.get("digits"), size=26, pick=True)}</tr></table>'
                    if n is not None else f'<div style="color:{GREEN};font-weight:700;font-size:18px">✦</div>')
            rows.append(f'<tr><td style="vertical-align:middle;padding:0 6px 0 0;width:32px">{mark}</td>'
                        f'<td style="vertical-align:middle;font-size:14px;padding:2px 0 8px">{e(text)}</td></tr>')
        return (_label(b["label"]) +
                f'<table role="presentation" cellpadding="0" cellspacing="0">{"".join(rows)}</table>')
    if t == "rule":
        return f'<div style="border-top:1px dashed {LINE};margin:14px 0 4px"></div>'
    if t == "card":
        sub = (f'<div style="color:{MUTED};font-size:14px;margin-top:2px">{e(b["sub"])}</div>'
               if b.get("sub") else "")
        when = f'<div style="margin-top:4px">{tag(*b["when"])}</div>' if b.get("when") else ""
        inner = "".join(_html_block(x) for x in b["blocks"])
        return (f'<div style="background:#fff;border:1px solid {LINE};border-radius:10px;'
                f'padding:12px 14px;margin:10px 0"><div style="font-weight:700;font-size:16px">'
                f'{e(b["title"])}</div>{when}{sub}{inner}</div>')
    if t == "draw":
        marks = b.get("marks") or [False] * len(b["numbers"])
        cells = [ball(n, digits=b.get("digits"), hit=m, pick=b.get("pick")) for n, m in zip(b["numbers"], marks)]
        extra = ""
        if b.get("special") and b["special"][1] is not None:
            name, n, colour = b["special"]
            cells += [f'<td style="padding:0 6px 6px 8px;color:{MUTED};font-size:13px">{e(name)}</td>',
                      ball(n, colour, digits=b.get("digits"), hit=b.get("special_mark"))]
        if b.get("note"):
            extra = f'<div style="color:{MUTED};font-size:13px">{e(b["note"])}</div>'
        return _label(b["label"]) + _row(cells) + extra
    if t == "chips":
        cells = []
        for n, caption in b["items"]:
            top = (ball(n, b.get("colour")) if isinstance(n, int)
                   else f'<td style="padding:0 6px 6px 0"><div style="padding:6px 10px;border-radius:16px;'
                        f'border:2px solid {INK};font-weight:700;font-size:14px;white-space:nowrap">{e(n)}</div></td>')
            cells.append(f'<td style="vertical-align:top;padding-right:4px">{_row([top])}'
                         f'<div style="color:{MUTED};font-size:12px;text-align:center;padding-right:6px">'
                         f'{e(caption)}</div></td>')
        return _label(b["label"], b.get("help")) + _row(cells)
    if t == "table":
        right = b.get("right", set())

        def cell(i, v, tag):
            align = "right" if i in right else "left"
            weight = "600" if tag == "th" else "400"
            colour = MUTED if tag == "th" else INK
            return (f'<{tag} style="text-align:{align};padding:5px 8px 5px 0;border-bottom:1px solid {LINE};'
                    f'font-size:14px;font-weight:{weight};color:{colour};white-space:nowrap">{e(str(v))}</{tag}>')
        head = "".join(cell(i, h, "th") for i, h in enumerate(b["head"]))
        rows = "".join("<tr>" + "".join(cell(i, v, "td") for i, v in enumerate(r)) + "</tr>"
                       for r in b["rows"])
        return (_label(b["label"], b.get("help")) if b.get("label") else "") + (
            f'<table role="presentation" cellpadding="0" cellspacing="0" style="border-collapse:collapse;'
            f'margin-top:6px"><tr>{head}</tr>{rows}</table>')
    if t == "bars":
        rows = []
        for name, pct in b["items"]:
            rows.append(
                f'<tr><td style="font-size:14px;padding:3px 10px 3px 0;white-space:nowrap">{e(name)}</td>'
                f'<td width="100%"><div style="background:#eef3ef;border-radius:4px"><div style="width:{max(pct, 2)}%;'
                f'height:12px;background:{GREEN};border-radius:4px"></div></div></td>'
                f'<td style="font-size:14px;font-weight:700;padding-left:10px;text-align:right">{pct}%</td></tr>')
        return (_label(b["label"], b.get("help")) +
                f'<table role="presentation" cellpadding="0" cellspacing="0" width="100%">{"".join(rows)}</table>')
    if t == "tiles":
        cells = "".join(
            f'<td style="vertical-align:top;width:50%;padding:0 6px 6px 0"><div style="background:#fff;'
            f'border:1px solid {LINE};border-radius:10px;padding:10px 12px"><div style="font-size:24px;'
            f'font-weight:700">{e(big)}</div><div style="font-size:14px;font-weight:600">{e(label)}</div>'
            f'<div style="color:{MUTED};font-size:13px">{e(help_text)}</div></div></td>'
            for big, label, help_text in b["items"])
        return f'<table role="presentation" cellpadding="0" cellspacing="0" width="100%"><tr>{cells}</tr></table>'
    raise ValueError(t)


def render_html(subject, overview, sections, footer):
    out = [f'<div style="margin:0;padding:0;background:#f4f4f1"><div style="max-width:640px;margin:0 auto;'
           f'padding:16px;font-family:{FONT};color:{INK};font-size:16px;line-height:1.45">',
           f'<div style="font-size:22px;font-weight:700;margin:4px 0 8px">{e(subject)}</div>']
    if overview:
        # One row per day: its date label, then what the email has for it.
        rows = "".join(
            f'<tr><td style="vertical-align:top;padding:6px 10px 6px 0">{tag(label, tone)}</td>'
            f'<td style="vertical-align:top;padding:6px 0;font-size:15px">'
            f'{"<br>".join(e(line) for line in lines)}</td></tr>'
            for label, lines, tone in overview)
        out.append(f'<div style="background:#fff;border:1px solid {LINE};border-radius:10px;padding:8px 14px">'
                   f'<div style="font-weight:600;margin-bottom:2px">In today\'s email</div>'
                   f'<table role="presentation" cellpadding="0" cellspacing="0">{rows}</table></div>')
    for s in sections:
        out.append(f'<div style="font-size:19px;font-weight:700;margin:28px 0 4px;padding-bottom:4px;'
                   f'border-bottom:3px solid {GREEN}">{e(s["title"])}</div>')
        if s.get("when"):
            out.append(f'<div style="margin:6px 0">{tag(*s["when"])}</div>')
        if s.get("how"):
            out.append(f'<div style="background:#eef3ef;border-radius:8px;padding:8px 12px;margin:8px 0;'
                       f'font-size:14px"><b>How to read this:</b> {e(s["how"])}</div>')
        out += [_html_block(b) for b in s["blocks"]]
    out.append(f'<div style="color:{MUTED};font-size:13px;margin-top:28px;border-top:1px solid {LINE};'
               f'padding-top:10px">{e(footer)}</div></div></div>')
    return "\n".join(out)


# ------------------------------------------------------------ plain text

def _text_block(b, indent=""):
    t = b["t"]
    if t == "help":
        return [f"{indent}({b['text']})"]
    if t == "label":
        return [f"{indent}{b['text']}:"]
    if t == "notes":
        w = (lambda n: str(n)) if b.get("digits") else (lambda n: f"{n:02d}")
        return [f"{indent}{b['label']}:"] + [f"{indent}  {w(n) if n is not None else '*'}  {text}"
                                             for n, text, _ in b["items"]]
    if t == "rule":
        return [f"{indent}- - -"]
    if t == "card":
        lines = ["", f"{indent}== {b['title']} =="]
        if b.get("when"):
            lines.append(f"{indent}[{b['when'][0]}]")
        if b.get("sub"):
            lines.append(f"{indent}{b['sub']}")
        for x in b["blocks"]:
            lines += _text_block(x, indent + "  ")
        return lines
    if t == "draw":
        w = (lambda n: str(n)) if b.get("digits") else (lambda n: f"{n:02d}")
        marks = b.get("marks") or [False] * len(b["numbers"])
        line = " ".join(w(n) + ("*" if m else "") for n, m in zip(b["numbers"], marks))
        if b.get("special") and b["special"][1] is not None:
            name, n, _ = b["special"]
            line += f"  {name}: {w(n)}" + ("*" if b.get("special_mark") else "")
        if any(marks) or b.get("special_mark"):
            line += "   (* = right)"
        out = [f"{indent}{b['label']}: {line}"]
        return out + ([f"{indent}{b['note']}"] if b.get("note") else [])
    if t == "chips":
        out = [f"{indent}{b['label']}: " + ", ".join(f"{n} ({c})" for n, c in b["items"])]
        return out + ([f"{indent}  ({b['help']})"] if b.get("help") else [])
    if t == "table":
        rows = [b["head"]] + b["rows"]
        widths = [max(len(str(r[i])) for r in rows) for i in range(len(b["head"]))]
        out = [f"{indent}{b['label']}"] if b.get("label") else []
        out += [f"{indent}  ({b['help']})"] if b.get("help") else []
        out += [indent + "  ".join(str(v).ljust(widths[i]) for i, v in enumerate(r)).rstrip() for r in rows]
        return out
    if t == "bars":
        return [f"{indent}{b['label']}:"] + [f"{indent}  {name}: {pct}%" for name, pct in b["items"]]
    if t == "tiles":
        return [f"{indent}{big} {label} ({help_text})" for big, label, help_text in b["items"]]
    raise ValueError(t)


def render_text(subject, overview, sections, footer):
    out = [subject, ""]
    if overview:
        out.append("In today's email:")
        for label, lines, _ in overview:
            out += [f"[{label}]"] + [f"  - {line}" for line in lines]
        out.append("")
    for s in sections:
        out += ["", s["title"].upper(), "-" * len(s["title"])]
        if s.get("when"):
            out.append(f"[{s['when'][0]}]")
        if s.get("how"):
            out.append(f"How to read this: {s['how']}")
        for b in s["blocks"]:
            out += _text_block(b)
    out += ["", footer]
    return "\n".join(out)
