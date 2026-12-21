"""Turns the email into HTML and plain text.

Email clients (Gmail above all) drop <style> blocks, flexbox and most modern
CSS, so everything here is tables and inline styles.

The email: a short headline, then parts, each under a full-width band:
  PREDICTIONS (what we think will happen)  dark green band, green titles
  RESULTS (what already happened)          grey band, muted titles and cards
  SCOREBOARD (how the predictions are doing so far)
then a footer (the longer explanations) and a sign-off line.

A part is {"label", "kind": "predict" | "result" | "score" | "note", "sections"}.
(A "note" part is a one-off message from nickumia, sent by hand.)
A section is {"title", "how" (one sentence, optional), "blocks", "next"
(optional "Next: ..." pointer)}. Blocks are dicts with a "t" (type):
  card    {"title", "sub", "blocks"}            a white box (one game)
  draw    {"label", "numbers", "special", "digits", "marks", "special_mark", "pick"}
          numbers as lottery balls; marks[i] fills ball i green (we got it
          right), pick draws them with a green outline (our picks);
          special = (name, number, colour) for the red ball or Fireball
  result  {"game", "when", "numbers", "marks", "digits", "special",
           "special_mark", "pick", "pick_marks", "pick_special", "got", "note"}
          one game's winning numbers on one line, our pick under it
  chips   {"label", "help", "items": [(number, caption)], "colour"}
  table   {"head": [...], "rows": [[...]], "right": {column indexes}}
  bars    {"label", "items": [(name, percent)]}
  tiles   {"items": [(big, label, help)]}   two per row
  notes   {"label", "items": [(number or None, text, colour)], "digits"}
  list    {"label", "items": [text]}        a tight one-line list
  help    {"text"}
  label   {"text"}
"""
from html import escape as e

INK = "#1f2328"
MUTED = "#5b616b"
LINE = "#dcdcd6"
GREEN = "#2f6f4f"
RED = "#c8102e"
ORANGE = "#e8590c"
GREY_BAND = "#6b7078"
FONT = "-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif"
BANDS = {"predict": GREEN, "result": GREY_BAND, "score": "#1f5fa8", "note": "#8a5a12"}


def ball(n, colour=None, digits=False, size=32, hit=False, pick=False):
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
    font = 15 if size >= 30 else 13
    return (f'<td style="padding:0 5px 5px 0"><div style="width:{size}px;height:{size}px;line-height:{size}px;'
            f'border-radius:50%;background:{fill};color:{ink};border:2px solid {edge};text-align:center;'
            f'font-weight:700;font-size:{font}px">{e(text)}</div></td>')


def _row(cells):
    return f'<table role="presentation" cellpadding="0" cellspacing="0"><tr>{"".join(cells)}</tr></table>'


def _label(text, help_text=None, muted=False):
    colour = MUTED if muted else INK
    out = f'<div style="font-weight:600;font-size:15px;margin:10px 0 2px;color:{colour}">{e(text)}</div>'
    if help_text:
        out += f'<div style="color:{MUTED};font-size:13px;margin:0 0 4px">{e(help_text)}</div>'
    return out


def _numbers_text(numbers, marks, digits):
    """Numbers as text, the ones we got right in bold green."""
    out = []
    for n, m in zip(numbers, marks or [False] * len(numbers), strict=False):
        s = e(str(n) if digits else f"{n:02d}")
        out.append(f'<b style="color:{GREEN}">{s}</b>' if m else s)
    return " ".join(out)


def _html_block(b, muted=False):
    t = b["t"]
    if t == "para":
        return f'<p style="font-size:16px;margin:8px 0">{e(b["text"])}</p>'
    if t == "help":
        return f'<div style="color:{MUTED};font-size:13px;margin:4px 0">{e(b["text"])}</div>'
    if t == "label":
        return _label(b["text"], muted=muted)
    if t == "list":
        items = "".join(f'<div style="font-size:14px;margin:1px 0">{e(x)}</div>' for x in b["items"])
        return (_label(b["label"], muted=muted) if b.get("label") else "") + items
    if t == "notes":
        rows = []
        for n, text, colour in b["items"]:
            mark = (f'<table role="presentation" cellpadding="0" cellspacing="0"><tr>'
                    f'{ball(n, colour, digits=b.get("digits"), size=24, pick=True)}</tr></table>'
                    if n is not None else f'<div style="color:{GREEN};font-weight:700;font-size:16px">✦</div>')
            rows.append(f'<tr><td style="vertical-align:middle;padding:0 6px 0 0;width:30px">{mark}</td>'
                        f'<td style="vertical-align:middle;font-size:13px;padding:1px 0 4px">{e(text)}</td></tr>')
        return (_label(b["label"]) +
                f'<table role="presentation" cellpadding="0" cellspacing="0">{"".join(rows)}</table>')
    if t == "card":
        sub = (f'<div style="color:{MUTED};font-size:13px;margin-top:1px">{e(b["sub"])}</div>'
               if b.get("sub") else "")
        inner = "".join(_html_block(x, muted) for x in b["blocks"])
        title_colour = MUTED if muted else INK
        return (f'<div style="background:#fff;border:1px solid {LINE};border-radius:10px;'
                f'padding:10px 12px;margin:8px 0"><div style="font-weight:700;font-size:16px;color:{title_colour}">'
                f'{e(b["title"])}</div>{sub}{inner}</div>')
    if t == "draw":
        marks = b.get("marks") or [False] * len(b["numbers"])
        cells = [ball(n, digits=b.get("digits"), hit=m, pick=b.get("pick")) for n, m in zip(b["numbers"], marks, strict=False)]
        if b.get("special") and b["special"][1] is not None:
            name, n, colour = b["special"]
            cells += [f'<td style="padding:0 5px 5px 6px;color:{MUTED};font-size:12px">{e(name)}</td>',
                      ball(n, colour, digits=b.get("digits"), hit=b.get("special_mark"))]
        extra = f'<div style="color:{MUTED};font-size:13px">{e(b["note"])}</div>' if b.get("note") else ""
        return (_label(b["label"]) if b.get("label") else "") + _row(cells) + extra
    if t == "result":
        cells = [ball(n, digits=b.get("digits"), size=26, hit=m)
                 for n, m in zip(b["numbers"], b.get("marks") or [False] * len(b["numbers"]), strict=False)]
        if b.get("special") and b["special"][1] is not None:
            name, n, colour = b["special"]
            cells += [f'<td style="padding:0 4px 5px 4px;color:{MUTED};font-size:11px">{e(name)}</td>',
                      ball(n, colour, digits=b.get("digits"), size=26, hit=b.get("special_mark"))]
        head = (f'<div style="font-size:14px;margin:8px 0 2px;color:{MUTED}"><b style="color:{INK}">'
                f'{e(b["game"])}</b> · {e(b["when"])}</div>')
        note = f'<div style="color:{MUTED};font-size:12px">{e(b["note"])}</div>' if b.get("note") else ""
        pick = ""
        if b.get("pick"):
            special = ""
            if b.get("pick_special") is not None:
                s = e(f"{b['pick_special']:02d}")
                special = f' · {e(b["special"][0])} ' + (f'<b style="color:{GREEN}">{s}</b>'
                                                        if b.get("special_mark") else s)
            pick = (f'<div style="font-size:13px;color:{MUTED}">Our pick: '
                    f'{_numbers_text(b["pick"], b.get("pick_marks"), b.get("digits"))}{special}'
                    f' — <b style="color:{GREEN if b["got"] else MUTED}">{b["got"]} right</b></div>')
        return head + note + _row(cells) + pick
    if t == "chips":
        cells = []
        for n, caption in b["items"]:
            top = (ball(n, b.get("colour"), size=28) if isinstance(n, int)
                   else f'<td style="padding:0 5px 5px 0"><div style="padding:4px 8px;border-radius:14px;'
                        f'border:2px solid {INK};font-weight:700;font-size:13px;white-space:nowrap">{e(n)}</div></td>')
            cells.append(f'<td style="vertical-align:top;padding-right:3px">{_row([top])}'
                         f'<div style="color:{MUTED};font-size:11px;text-align:center;padding-right:5px">'
                         f'{e(caption)}</div></td>')
        return _label(b["label"], b.get("help")) + _row(cells)
    if t == "table":
        right = b.get("right", set())

        def cell(i, v, tag):
            align = "right" if i in right else "left"
            weight = "600" if tag == "th" else "400"
            colour = MUTED if tag == "th" or muted else INK
            return (f'<{tag} style="text-align:{align};padding:4px 7px 4px 0;border-bottom:1px solid {LINE};'
                    f'font-size:13px;font-weight:{weight};color:{colour};white-space:nowrap">{e(str(v))}</{tag}>')
        head = "".join(cell(i, h, "th") for i, h in enumerate(b["head"]))
        rows = "".join("<tr>" + "".join(cell(i, v, "td") for i, v in enumerate(r)) + "</tr>"
                       for r in b["rows"])
        return (_label(b["label"], b.get("help"), muted) if b.get("label") else "") + (
            f'<table role="presentation" cellpadding="0" cellspacing="0" style="border-collapse:collapse;'
            f'margin-top:4px"><tr>{head}</tr>{rows}</table>')
    if t == "bars":
        rows = []
        for name, pct in b["items"]:
            rows.append(
                f'<tr><td style="font-size:13px;padding:2px 8px 2px 0;white-space:nowrap">{e(name)}</td>'
                f'<td width="100%"><div style="background:#eef3ef;border-radius:4px"><div style="width:{max(pct, 2)}%;'
                f'height:10px;background:{GREEN};border-radius:4px"></div></div></td>'
                f'<td style="font-size:13px;font-weight:700;padding-left:8px;text-align:right">{pct}%</td></tr>')
        return (_label(b["label"], b.get("help")) +
                f'<table role="presentation" cellpadding="0" cellspacing="0" width="100%">{"".join(rows)}</table>')
    if t == "tiles":
        items = b["items"]
        rows = []
        for i in range(0, len(items), 2):
            cells = "".join(
                f'<td style="vertical-align:top;width:50%;padding:0 6px 6px 0"><div style="background:#fff;'
                f'border:1px solid {LINE};border-radius:10px;padding:8px 10px"><div style="font-size:20px;'
                f'font-weight:700">{e(big)}</div><div style="font-size:13px;font-weight:600">{e(label)}</div>'
                f'<div style="color:{MUTED};font-size:12px">{e(help_text)}</div></div></td>'
                for big, label, help_text in items[i:i + 2])
            if len(items[i:i + 2]) == 1:
                cells += '<td style="width:50%"></td>'
            rows.append(f"<tr>{cells}</tr>")
        return f'<table role="presentation" cellpadding="0" cellspacing="0" width="100%">{"".join(rows)}</table>'
    raise ValueError(t)


def render_html(subject, headline, parts, footer, signoff):
    out = [f'<div style="margin:0;padding:0;background:#f4f4f1"><div style="max-width:640px;margin:0 auto;'
           f'padding:12px;font-family:{FONT};color:{INK};font-size:16px;line-height:1.4">',
           f'<div style="font-size:20px;font-weight:700;margin:2px 0 6px">{e(subject)}</div>']
    if headline:
        lines = "".join(f'<div style="margin:2px 0"><b>{e(label)}:</b> {e(text)}</div>' for label, text in headline)
        out.append(f'<div style="background:#fff;border:1px solid {LINE};border-radius:10px;padding:8px 12px;'
                   f'font-size:15px">{lines}</div>')
    for part in parts:
        muted = part["kind"] == "result"
        out.append(f'<div style="background:{BANDS[part["kind"]]};color:#fff;font-weight:700;font-size:17px;'
                   f'letter-spacing:0.3px;padding:9px 12px;border-radius:8px;margin:22px 0 4px">'
                   f'{e(part["label"])}</div>')
        for s in part["sections"]:
            colour = MUTED if muted else INK
            rule = LINE if muted else GREEN
            out.append(f'<div style="font-size:18px;font-weight:700;color:{colour};margin:16px 0 2px;'
                       f'padding-bottom:3px;border-bottom:{"1px" if muted else "3px"} solid {rule}">'
                       f'{e(s["title"])}</div>')
            if s.get("how"):
                out.append(f'<div style="color:{MUTED};font-size:13px;margin:4px 0 2px">{e(s["how"])}</div>')
            out += [_html_block(b, muted) for b in s["blocks"]]
            if s.get("next"):
                out.append(f'<div style="color:{MUTED};font-size:13px;font-style:italic;margin:8px 0 0">'
                           f'{e(s["next"])} ↓</div>')
    paragraphs = "".join('<p style="margin:0 0 6px">' + e(p) + "</p>" for p in footer)
    out.append(f'<div style="color:{MUTED};font-size:12px;margin-top:22px;border-top:1px solid {LINE};'
               f'padding-top:8px">{paragraphs}</div>')
    out.append(f'<div style="text-align:center;font-size:14px;margin:12px 0 4px">{e(signoff)}</div></div></div>')
    return "\n".join(out)


# ------------------------------------------------------------ plain text

def _plain_numbers(numbers, marks, digits):
    w = (lambda n: str(n)) if digits else (lambda n: f"{n:02d}")
    return " ".join(w(n) + ("*" if m else "") for n, m in zip(numbers, marks or [False] * len(numbers), strict=False))


def _text_block(b, indent=""):
    t = b["t"]
    if t == "para":
        return ["", f"{indent}{b['text']}"]
    if t == "help":
        return [f"{indent}({b['text']})"]
    if t == "label":
        return [f"{indent}{b['text']}:"]
    if t == "list":
        return ([f"{indent}{b['label']}:"] if b.get("label") else []) + [f"{indent}  {x}" for x in b["items"]]
    if t == "notes":
        w = (lambda n: str(n)) if b.get("digits") else (lambda n: f"{n:02d}")
        return [f"{indent}{b['label']}:"] + [f"{indent}  {w(n) if n is not None else '*'}  {text}"
                                             for n, text, _ in b["items"]]
    if t == "card":
        lines = ["", f"{indent}== {b['title']} =="]
        if b.get("sub"):
            lines.append(f"{indent}{b['sub']}")
        for x in b["blocks"]:
            lines += _text_block(x, indent + "  ")
        return lines
    if t == "draw":
        line = _plain_numbers(b["numbers"], b.get("marks"), b.get("digits"))
        if b.get("special") and b["special"][1] is not None:
            name, n, _ = b["special"]
            line += f"  {name}: {n if b.get('digits') else f'{n:02d}'}" + ("*" if b.get("special_mark") else "")
        out = [f"{indent}{b['label']}: {line}" if b.get("label") else f"{indent}{line}"]
        return out + ([f"{indent}{b['note']}"] if b.get("note") else [])
    if t == "result":
        line = _plain_numbers(b["numbers"], b.get("marks"), b.get("digits"))
        if b.get("special") and b["special"][1] is not None:
            name, n, _ = b["special"]
            line += f"  {name}: {n:02d}" + ("*" if b.get("special_mark") else "")
        out = [f"{indent}{b['game']} · {b['when']}: {line}"]
        if b.get("note"):
            out.append(f"{indent}  ({b['note']})")
        if b.get("pick"):
            pick = _plain_numbers(b["pick"], b.get("pick_marks"), b.get("digits"))
            if b.get("pick_special") is not None:
                pick += f"  {b['special'][0]}: {b['pick_special']:02d}" + ("*" if b.get("special_mark") else "")
            out.append(f"{indent}  Our pick: {pick} — {b['got']} right (* = right)")
        return out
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


def render_text(subject, headline, parts, footer, signoff):
    out = [subject, ""]
    out += [f"{label}: {text}" for label, text in headline]
    for part in parts:
        out += ["", f"=== {part['label'].upper()} ==="]
        for s in part["sections"]:
            out += ["", s["title"].upper(), "-" * len(s["title"])]
            if s.get("how"):
                out.append(s["how"])
            for b in s["blocks"]:
                out += _text_block(b)
            if s.get("next"):
                out += ["", f"{s['next']} ↓"]
    for p in footer:
        out += ["", p]
    out += ["", signoff]
    return "\n".join(out)
