#!/usr/bin/env python3
"""One-shot migration: Flask-era content -> Astro content/ folder.

Reads the post HTML + *_meta.py pairs under src/app and the python data
modules (resume, NLP realms, privacy) and writes:

  content/posts/<id>.html   front matter (YAML) + original HTML body
  content/data/*.json       structured page data

Post ids, titles and ordering come from the content_pages list in static.sh
so the generated URLs match what is deployed today.

Run from the repo root:  python3 scripts/migrate/migrate_content.py
Deleted together with src/ once the migration is complete.
"""
import importlib.util
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "src" / "app"
OUT = ROOT / "content"


def load_module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return {k: v for k, v in vars(mod).items() if not k.startswith("_")}


def static_sh_pages():
    """Parse content_pages from static.sh -> [(order, id, raw_name, kind, draft)]."""
    text = (ROOT / "static.sh").read_text()
    block = text.split("declare -a content_pages=(", 1)[1].split("\n)", 1)[0]
    pages = []
    for line in block.splitlines():
        m = re.match(r"\s*(#\s*)?\[(\d+)\]='(\S+) (\S+) (\S+)'", line)
        if m:
            draft, order, pid, name, kind = m.groups()
            pages.append((int(order), pid, name, kind, bool(draft)))
    return pages


def find_post(pid):
    base = pid.split("/")[-1]
    hits = [p for p in APP.rglob(f"{base}.html")
            if p.relative_to(APP).as_posix().endswith(pid + ".html")]
    return hits[0] if hits else None


class Dumper(yaml.SafeDumper):
    pass


# Keep multi-line strings readable in front matter.
Dumper.add_representer(str, lambda d, s: d.represent_scalar(
    "tag:yaml.org,2002:str", s, style="|" if "\n" in s else None))


def front_matter(meta):
    return yaml.dump(meta, Dumper=Dumper, allow_unicode=True,
                     sort_keys=False, width=1000)


def main():
    (OUT / "posts").mkdir(parents=True, exist_ok=True)
    (OUT / "data").mkdir(parents=True, exist_ok=True)

    written = []
    for order, pid, raw_name, kind, draft in static_sh_pages():
        if kind != "singlepost" or pid == "privacy":
            continue  # realm/kumia pages are data-driven, handled below
        html = find_post(pid)
        if html is None:
            raise SystemExit(f"missing html for {pid}")
        meta_path = html.with_name(html.stem + "_meta.py")
        meta = load_module(meta_path) if meta_path.exists() else {}
        # Home-page listing falls back to the static.sh name (underscores -> spaces).
        fm = {"title": meta.pop("title", raw_name.replace("_", " ")),
              "posted_time": meta.pop("posted_time", "")}
        fm.update(meta)
        fm["section"] = html.relative_to(APP).parts[0]  # kumia | nlp | travel
        fm["order"] = order
        # Exact <title> the old build produced. utterances keys comment
        # threads on it, so it must not change.
        fm["page_title"] = f"Kamutiv Tech | {raw_name}"
        if draft:
            fm["draft"] = True
        # The old template loaded these on every page; only this post uses them.
        if pid == "career-day":
            fm["css"] = ["career_day.css"]
            fm["scripts"] = ["career_day.js"]
        dest = OUT / "posts" / f"{pid}.html"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("---\n" + front_matter(fm) + "---\n" + html.read_text())
        written.append(pid)

    # Privacy is a plain page; keep it as a post-shaped file.
    priv = load_module(APP / "general.py")["privacy"]
    (OUT / "posts" / "privacy.html").write_text(
        "---\n" + front_matter({"title": priv["title"], "posted_time": "",
                                "section": "general", "order": 91017,
                                "page_title": "Kamutiv Tech | Privacy",
                                "unlisted": True})
        + "---\n" + priv["body"])
    written.append("privacy")

    resume = load_module(APP / "kumia" / "resume.py")
    (OUT / "data" / "resume.json").write_text(json.dumps(
        {"publications": resume["publications"],
         "experiences": resume["experiences"],
         "educations": resume["educations"]}, indent=2, ensure_ascii=False) + "\n")

    mp = load_module(APP / "nlp" / "model_pages.py")
    realms = {
        "processing": {"domain": mp["openings_parry"], "asteroids": mp["asteroid_parry_json"]},
        "language": {"domain": mp["openings_lalita"], "asteroids": mp["asteroid_lalita_json"]},
        "natural": {"domain": mp["openings_nick"], "asteroids": mp["asteroid_nick_json"]},
    }
    (OUT / "data" / "realms.json").write_text(
        json.dumps(realms, indent=2, ensure_ascii=False) + "\n")

    syntax = load_module(APP / "nlp" / "syntax.py")["syntax_content"]
    (OUT / "data" / "syntax.json").write_text(
        json.dumps(syntax, indent=2, ensure_ascii=False) + "\n")

    print(f"{len(written)} posts, resume.json, realms.json, syntax.json")


if __name__ == "__main__":
    main()
