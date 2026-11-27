#!/usr/bin/env python3
"""Daily SAT Prep toolkit for D.  Run from the repo root.

  python3 tools/sat.py today                                  today's date in New York (ET)
  python3 tools/sat.py latest                                 most recent published set
  python3 tools/sat.py extract PAGE                           a page's daily data as JSON
  python3 tools/sat.py results PAGE EMAIL.txt [EMAIL2.txt..]  read D's results email, score it, apply the level rule
  python3 tools/sat.py plan --date D [--results R.json]       plan for the next set
  python3 tools/sat.py build DATA.js --date D                 write D.html from _template.html, add it to index.html
  python3 tools/sat.py check PAGE [--plan P.json]             validate the set + headless browser test
  python3 tools/sat.py email PAGE [--results R.json]          D's daily email as JSON (subject, body, htmlBody)
  python3 tools/sat.py reminder PAGE                          a "your set is still open" email as JSON
  python3 tools/sat.py status --outcome WORD                  write status.json (heartbeat; no scores)
  python3 tools/sat.py pushed                                 exit 0 only if GitHub's main == this commit

Scores never go into this public repo: they live only in the results emails.
The level state travels with each page (LEVEL_STATE in its daily data).
"""
import argparse, datetime as dt, html, json, os, re, socket, subprocess, sys, time, urllib.parse

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = "https://dpatadia1.github.io/Daily-SAT-Prep/"
TZ = "America/New_York"

SECTIONS = {"math": "ABCD", "ela": "EFGH"}
SECTION_LABEL = {"math": "Math", "ela": "Reading & Writing"}
DOMAINS = {"A": "Algebra", "B": "Advanced Math", "C": "Problem-Solving & Data Analysis",
           "D": "Geometry & Trigonometry", "E": "Craft & Structure", "F": "Information & Ideas",
           "G": "Standard English Conventions", "H": "Expression of Ideas"}
SET_TITLES = {k: ("Math · " if k in "ABCD" else "R&W · ") + v for k, v in DOMAINS.items()}
STD = {"A": "Linear equations, inequalities & systems", "B": "Quadratics, functions & exponentials",
       "C": "Ratios, percents, statistics & probability", "D": "Triangles, circles, volume & right-triangle trig",
       "E": "Words in context, text purpose & cross-text connections",
       "F": "Central ideas, inferences & command of evidence",
       "G": "Grammar, punctuation & sentence structure", "H": "Transitions & rhetorical synthesis"}
# Questions per domain before adjusting for weak spots (20 per section).
BASE = {"math": {"A": 6, "B": 6, "C": 4, "D": 4}, "ela": {"E": 5, "F": 5, "G": 6, "H": 4}}
MIN_DOM, MAX_DOM = 3, 9
# Easy / Medium / Hard counts out of 20 at each level.
MIX = {1: {"E": 10, "M": 8, "H": 2}, 2: {"E": 8, "M": 8, "H": 4}, 3: {"E": 6, "M": 8, "H": 6},
       4: {"E": 4, "M": 8, "H": 8}, 5: {"E": 2, "M": 6, "H": 12}}
LEVEL_NAMES = {1: "Foundation", 2: "Building", 3: "Core", 4: "Advanced", 5: "Top"}
EASIER = {"H": "M", "M": "E", "E": "E"}
RULES = ("Each section has its own level (1-5). Levelling score = right answers / questions, where a right "
         "answer after opening the hint counts half and a skip counts zero. Up one level at 85%+, or 75%+ on "
         "two sets in a row at the same level. Down one level under 50%, or under 60% on two sets in a row. "
         "Otherwise stay. One level at a time; no results means no change.")


def next_level(level, pct, prev):
    """Same rule as nextLevel() in the page. check verifies they agree."""
    e = 1e-9
    has_prev = isinstance(prev, (int, float))
    if pct >= 0.85 - e or (pct >= 0.75 - e and has_prev and prev >= 0.75 - e):
        return min(5, level + 1)
    if pct < 0.50 - e or (pct < 0.60 - e and has_prev and prev < 0.60 - e):
        return max(1, level - 1)
    return level


# ---------------------------------------------------------------- helpers
def now_et():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo(TZ))
    except Exception:  # pragma: no cover
        return dt.datetime.utcnow() - dt.timedelta(hours=5)


def long_label(d):
    return f"{d:%A}, {d:%B} {d.day}, {d.year}"


def short_label(d):
    return f"{d:%a}, {d:%b} {d.day}"


def parse_date(s):
    return dt.date.fromisoformat(s)


def plain(s):
    s = re.sub(r"<br\s*/?>", "\n", str(s or ""))
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"[ \t]+", " ", html.unescape(s)).strip()


def out(obj, path=None):
    text = json.dumps(obj, indent=2, ensure_ascii=False)
    if path:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    print(text)


def pages():
    return sorted(f for f in os.listdir(REPO) if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.html", f))


def page_path(p):
    return p if os.path.isabs(p) or os.path.exists(p) else os.path.join(REPO, p)


def data_block(text):
    a = text.index("const DATE_KEY")
    b = text.index("/* ===== END DAILY DATA")
    return a, b


def extract(path):
    text = open(page_path(path), encoding="utf-8").read()
    a, b = data_block(text)
    js = text[a:b] + r"""
;const __o = {DATE_KEY, DATE_LABEL, TOPIC_DAY, TOPIC_NAME, SET_NAMES,
  LEVEL_STATE: (typeof LEVEL_STATE !== "undefined") ? LEVEL_STATE : null,
  TIPS: (typeof TIPS !== "undefined") ? TIPS : null,
  QUESTIONS: QUESTIONS.map(q => ({n:q.n, set:q.set, lvl:q.lvl || null, skill:q.skill || null, std:q.std || "",
    setTitle:q.setTitle || "", prompt:String(q.prompt || ""), hint:String(q.hint || ""), exp:String(q.exp || ""),
    parts:q.parts.map(p => ({type:p.type, label:p.label, options:p.options || null,
      correct:(p.correct === undefined ? null : p.correct), tol:(p.tol === undefined ? null : p.tol),
      accept:p.accept || null, re:p.re || null, show:p.show || ""}))}))};
process.stdout.write(JSON.stringify(__o));
"""
    r = subprocess.run(["node", "-"], input=js, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise SystemExit(f"Could not read the daily data in {path}:\n{r.stderr[-2000:]}")
    meta = json.loads(r.stdout)
    meta["file"] = os.path.basename(path)
    return meta


def level_state(meta):
    ls = meta.get("LEVEL_STATE") or {}
    res = {}
    for sec in SECTIONS:
        s = ls.get(sec) or {}
        prev = s.get("prevPct")
        res[sec] = {"level": int(s.get("level") or 3), "prevPct": prev if isinstance(prev, (int, float)) else None}
    return res


# ---------------------------------------------------------------- results
CODE_RE = re.compile(r"CODE\[d=(\d{4}-\d{2}-\d{2});lv=(\d)\.(\d);q=((?:\d+[cws]h?)+)\]")
LABELS = r"(?:Missed:|Skipped|Written answers|By difficulty|By domain|To review|Hints opened|Unaided|Score|Time|Levels this set|Math:|R&W:|Final question|Challenge question|Per question|Skill per question|Standards|CODE|\(Sent)"


def _qs(s):
    return [int(x) for x in re.findall(r"Q(\d+)", s or "")]


def parse_results(text, meta):
    """Return (codes, info). codes: {n: (result c/w/s, hint bool)}."""
    warnings = []
    flat = re.sub(r"\s+", "", text)
    m = CODE_RE.search(flat)
    n_all = [q["n"] for q in meta["QUESTIONS"]]
    if m:
        date = m.group(1)
        lv = {"math": int(m.group(2)), "ela": int(m.group(3))}
        codes = {}
        for n, r, h in re.findall(r"(\d+)([cws])(h?)", m.group(4)):
            codes.setdefault(int(n), (r, bool(h)))
        source = "code"
    else:
        source = "text"
        norm = re.sub(r"\s+", " ", text)
        dm = re.search(r"SAT Prep \(D\)\s*[—–-]\s*([A-Za-z]+, [A-Za-z]+ \d{1,2}, \d{4})", norm)
        if not dm:
            raise ValueError("No CODE line and no 'SAT Prep (D) — <date>' line: not a results email.")
        date = dt.datetime.strptime(dm.group(1), "%A, %B %d, %Y").date().isoformat()
        lv = None
        mm = re.search(r"Missed:\s*(.*?)(?=\s" + LABELS.replace("Missed:|", "") + r"|$)", norm)
        sm = re.search(r"Skipped[^:]*:\s*(.*?)(?=\s" + LABELS.replace("Skipped|", "") + r"|$)", norm)
        hm = re.search(r"Hints opened:\s*\d+(?:\s*[—–-]\s*on\s*(.*?))?(?=\s" + LABELS + r"|$)", norm)
        missed = set(_qs(mm.group(1))) if mm else set()
        skipped = set(_qs(sm.group(1))) if sm else set()
        hints = set(_qs(hm.group(1))) if hm and hm.group(1) else set()
        if not mm:
            warnings.append("No 'Missed:' line found; counted every attempted question as right.")
        codes = {n: ("s" if n in skipped else "w" if n in missed else "c", n in hints and n not in skipped) for n in n_all}
        warnings.append("Read from the text lines (no CODE line). Fine for older pages; edited text would mislead it.")
    if date != meta["DATE_KEY"]:
        raise ValueError(f"These results are for {date}, not {meta['DATE_KEY']}.")
    missing = [n for n in n_all if n not in codes]
    if missing:
        warnings.append(f"No result for Q{', Q'.join(map(str, missing))}; counted as skipped.")
        for n in missing:
            codes[n] = ("s", False)
    page_lv = level_state(meta)
    if lv and any(lv[s] != page_lv[s]["level"] for s in SECTIONS):
        warnings.append(f"CODE says levels {lv}, the page says {page_lv}; using the page.")
    # Cross-check the human-readable score against CODE (catches edited emails).
    sc = re.search(r"Score:\s*(\d+)\s*/\s*(\d+)", re.sub(r"\s+", " ", text))
    if sc and source == "code":
        att = [n for n in n_all if codes[n][0] != "s"]
        right = sum(1 for n in att if codes[n][0] == "c")
        if (int(sc.group(1)), int(sc.group(2))) != (right, len(att)):
            warnings.append(f"The 'Score:' line ({sc.group(1)}/{sc.group(2)}) does not match CODE ({right}/{len(att)}). "
                            "The email text may have been edited; CODE was used.")
    return codes, {"date": date, "source": source, "warnings": warnings}


def score(meta, codes):
    ls = level_state(meta)
    res = {"sections": {}, "retest": {}}
    for sec, sets in SECTIONS.items():
        qs = [q for q in meta["QUESTIONS"] if q["set"] in sets]
        s = {"n": len(qs), "right": 0, "eff": 0.0, "hints": 0, "skipped": 0,
             "by_difficulty": {"E": [0, 0], "M": [0, 0], "H": [0, 0]}, "domains": {}}
        retest = []
        for q in qs:
            r, h = codes.get(q["n"], ("s", False))
            ok = r == "c"
            d = s["domains"].setdefault(q["set"], {"name": DOMAINS.get(q["set"], q["set"]), "n": 0, "right": 0, "eff": 0.0})
            d["n"] += 1
            lvl = q.get("lvl") or "?"
            s["by_difficulty"].setdefault(lvl, [0, 0])[1] += 1
            if ok:
                s["right"] += 1
                s["eff"] += 0.5 if h else 1.0
                d["right"] += 1
                d["eff"] += 0.5 if h else 1.0
                s["by_difficulty"][lvl][0] += 1
            if h and r != "s":
                s["hints"] += 1
            if r == "s":
                s["skipped"] += 1
            if not ok:
                retest.append({"n": q["n"], "set": q["set"], "domain": DOMAINS.get(q["set"]), "lvl": lvl,
                               "skill": q.get("skill") or q.get("std"), "status": "skipped" if r == "s" else "missed",
                               "retest_lvl": EASIER.get(lvl, "E") if r == "s" else lvl,
                               "prompt": plain(q["prompt"])[:160]})
        for d in s["domains"].values():
            d["acc"] = round(d["eff"] / d["n"], 3) if d["n"] else None
        s["pct"] = round(s["eff"] / s["n"], 4) if s["n"] else 0.0
        s["level"] = ls[sec]["level"]
        s["prevPct"] = ls[sec]["prevPct"]
        s["next"] = next_level(s["level"], s["pct"], s["prevPct"])
        s["newPrevPct"] = None if s["next"] != s["level"] else s["pct"]
        s["change"] = "up" if s["next"] > s["level"] else "down" if s["next"] < s["level"] else "same"
        res["sections"][sec] = s
        retest.sort(key=lambda x: (x["status"] != "skipped", "EMH".find(x["lvl"]) if x["lvl"] in "EMH" else 9, x["n"]))
        res["retest"][sec] = retest
    res["codes"] = {str(n): r + ("h" if h else "") for n, (r, h) in sorted(codes.items())}
    return res


def cmd_results(a):
    meta = extract(a.page)
    errors = []
    for f in a.emails:
        text = open(f, encoding="utf-8", errors="replace").read()
        try:
            codes, info = parse_results(text, meta)
        except ValueError as e:
            errors.append(f"{f}: {e}")
            continue
        r = score(meta, codes)
        r.update({"date": info["date"], "page": meta["file"], "email_file": f, "source": info["source"],
                  "warnings": info["warnings"], "rules": RULES})
        out(r, a.out)
        return
    raise SystemExit("No usable results email:\n  " + "\n  ".join(errors))


# ---------------------------------------------------------------- plan
def allocate(sec, sres):
    base = BASE[sec]
    if not sres:
        return dict(base)
    def factor(acc):
        if acc is None:
            return 1.0
        return 1.6 if acc < 0.5 else 1.3 if acc < 0.7 else 0.8 if acc >= 0.9 else 1.0
    w = {d: base[d] * factor((sres["domains"].get(d) or {}).get("acc")) for d in base}
    tot = sum(w.values())
    raw = {d: 20 * w[d] / tot for d in base}
    cnt = {d: max(MIN_DOM, min(MAX_DOM, int(raw[d]))) for d in base}
    while sum(cnt.values()) < 20:
        d = max((d for d in cnt if cnt[d] < MAX_DOM), key=lambda d: (raw[d] - cnt[d], -ord(d)))
        cnt[d] += 1
    while sum(cnt.values()) > 20:
        d = max((d for d in cnt if cnt[d] > MIN_DOM), key=lambda d: (cnt[d] - raw[d], ord(d)))
        cnt[d] -= 1
    return cnt


def split_difficulty(cnt, mix):
    doms = list(cnt)
    res = {d: {L: int(cnt[d] * mix[L] / 20) for L in "EMH"} for d in doms}
    def need():
        return {L: mix[L] - sum(res[x][L] for x in doms) for L in "EMH"}
    for d in doms:
        while sum(res[d].values()) < cnt[d]:
            nd = need()
            L = max("EMH", key=lambda L: (nd[L], -"EMH".index(L)))
            res[d][L] += 1
    for _ in range(100):
        nd = need()
        over = [L for L in "EMH" if nd[L] < 0]
        under = [L for L in "EMH" if nd[L] > 0]
        if not over or not under:
            break
        d = max(doms, key=lambda d: res[d][over[0]])
        res[d][over[0]] -= 1
        res[d][under[0]] += 1
    return res


def cmd_plan(a):
    date = parse_date(a.date)
    prior = [p for p in pages() if p[:10] < a.date]
    if not prior:
        raise SystemExit("No earlier set to plan from.")
    last = extract(prior[-1])
    res = json.load(open(a.results, encoding="utf-8")) if a.results else None
    if res and res.get("date") != last["DATE_KEY"]:
        raise SystemExit(f"Results are for {res.get('date')}, but the latest set is {last['DATE_KEY']}.")
    ls = level_state(last)
    sections, retest, state = {}, {}, {}
    first_n = 1
    for sec, sets in SECTIONS.items():
        sres = res["sections"][sec] if res else None
        level = sres["next"] if sres else ls[sec]["level"]
        prev = sres["newPrevPct"] if sres else ls[sec]["prevPct"]
        state[sec] = {"level": level, "prevPct": prev}
        cnt = allocate(sec, sres)
        nums, n = {}, first_n
        for d in sets:
            nums[d] = [n, n + cnt[d] - 1]
            n += cnt[d]
        first_n = n
        sections[sec] = {"level": level, "level_name": LEVEL_NAMES[level], "mix": MIX[level], "domains": cnt,
                         "question_numbers": nums, "per_domain_difficulty": split_difficulty(cnt, MIX[level]),
                         "set_titles": {d: SET_TITLES[d] for d in sets}, "std": {d: STD[d] for d in sets}}
        retest[sec] = (res["retest"][sec] if res else [])[:6]
    recent, tips = [], []
    for p in pages():
        if p[:10] >= a.date:
            continue
        m = extract(p) if p != prior[-1] else last
        for k in ("math", "ela"):
            tips += [plain(t.get("t")) for t in ((m.get("TIPS") or {}).get(k) or [])]
        if p in prior[-3:]:
            recent += [f"{m['DATE_KEY']} Q{q['n']} [{q['set']}/{q.get('lvl')}] {q.get('skill') or ''}" for q in m["QUESTIONS"]]
    plan = {
        "date": a.date, "label": long_label(date), "file": f"{a.date}.html", "url": SITE + f"{a.date}.html",
        "topic_day": int(last.get("TOPIC_DAY") or 0) + 1,
        "based_on": {"set": last["DATE_KEY"], "results": bool(res)},
        "level_state": state,
        "level_state_js": "const LEVEL_STATE = {math:{level:%d, prevPct:%s}, ela:{level:%d, prevPct:%s}};" % (
            state["math"]["level"], json.dumps(state["math"]["prevPct"]),
            state["ela"]["level"], json.dumps(state["ela"]["prevPct"])),
        "sections": sections, "retest": retest,
        "recent_skills_last_3_sets": recent, "tip_titles_already_used": sorted(set(t for t in tips if t)),
        "rules": RULES,
        "level_changes": {sec: (res["sections"][sec]["change"] if res else "no results — unchanged") for sec in SECTIONS},
    }
    out(plan, a.out)


# ---------------------------------------------------------------- build
def js_str(s):
    return s.replace("\\", "\\\\").replace('"', '\\"')


def cmd_build(a):
    tpl_path = os.path.join(REPO, "_template.html")
    tpl = open(tpl_path, encoding="utf-8").read()
    ta, tb = data_block(tpl)
    data = open(a.data, encoding="utf-8").read().strip()
    if not data.startswith("const DATE_KEY"):
        raise SystemExit("The data file must start with: const DATE_KEY")
    if "/* ===== END DAILY DATA" in data or "BEGIN DAILY DATA" in data:
        raise SystemExit("The data file must hold only the daily data, not the markers.")
    page = tpl[:ta] + data + "\n" + tpl[tb:]
    pa, pb = data_block(page)
    assert page[:pa] == tpl[:ta] and page[pb:] == tpl[tb:], "Template parts changed."
    dest = os.path.join(REPO, f"{a.date}.html")
    with open(dest, "w", encoding="utf-8") as f:
        f.write(page)
    meta = extract(dest)
    if meta["DATE_KEY"] != a.date:
        raise SystemExit(f"DATE_KEY is {meta['DATE_KEY']}, expected {a.date}.")
    idx_path = os.path.join(REPO, "index.html")
    idx = open(idx_path, encoding="utf-8").read()
    if f'file:"{a.date}.html"' not in idx:
        line = '  {file:"%s.html", label:"%s", topic:"%s"},\n' % (
            a.date, js_str(plain(meta["DATE_LABEL"])), js_str(plain(meta["TOPIC_NAME"])))
        key = "const SETS = [\n"
        if key not in idx:
            raise SystemExit("index.html has no 'const SETS = [' line.")
        idx = idx.replace(key, key + line, 1)
        with open(idx_path, "w", encoding="utf-8") as f:
            f.write(idx)
    print(f"built {os.path.basename(dest)} ({len(page)} bytes); index.html lists it")


# ---------------------------------------------------------------- check
ANSWER_JS = r"""(opt) => {
  const problems = [];
  const hb = document.querySelector(`[data-hint="${opt.hint}"]`); if(hb) hb.click(); else problems.push("no hint button on Q" + opt.hint);
  const sb = document.querySelector(`[data-skip="${opt.skip}"]`); if(sb) sb.click(); else problems.push("no skip button on Q" + opt.skip);
  QUESTIONS.forEach(q => q.parts.forEach((p, i) => {
    if(q.n === opt.skip) return;
    const fid = `f-${q.n}-${i}`, wrong = q.n === opt.wrong;
    if(p.type === "choice"){
      const radios = [...document.getElementsByName(fid)];
      const t = wrong ? radios.find(r => r.value !== p.correct) : radios.find(r => r.value === p.correct);
      if(t) t.click(); else problems.push("cannot select the answer on Q" + q.n);
    } else {
      const el = document.getElementById(fid);
      if(!el){ problems.push("no input on Q" + q.n); return; }
      let v = p.type === "num" ? String(p.correct) : (p.accept && p.accept.length ? p.accept[0] : "");
      if(wrong) v = p.type === "num" ? String(Number(p.correct) + 7) : "zzz";
      el.value = v; el.dispatchEvent(new Event("input", {bubbles:true}));
    }
  }));
  return problems;
}"""


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def browser_test(path, meta, errors, notes):
    from playwright.sync_api import sync_playwright
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
                           cwd=os.path.dirname(os.path.abspath(path)), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}/{os.path.basename(path)}"
    N = len(meta["QUESTIONS"])
    try:
        with sync_playwright() as p:
            try:
                b = p.chromium.launch()
            except Exception:
                b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
            perr = []
            ctx = b.new_context(viewport={"width": 420, "height": 900})
            pg = ctx.new_page()
            pg.on("pageerror", lambda e: perr.append(str(e)))
            for _ in range(60):
                try:
                    pg.goto(url, wait_until="load")
                    break
                except Exception:
                    time.sleep(0.1)
            got = pg.locator("section.q").count()
            if got != N:
                errors.append(f"browser: {got} questions rendered, expected {N}")
            badge = pg.locator("#lvlBadge").inner_text()
            ls = level_state(meta)
            want = f"Math Level {ls['math']['level']} · R&W Level {ls['ela']['level']}"
            if badge.strip() != want:
                errors.append(f"browser: level badge reads {badge!r}, expected {want!r}")
            if "tricks" not in pg.locator("#tipsCard").inner_text().lower():
                errors.append("browser: tips card missing")
            probs = pg.evaluate(ANSWER_JS, {"hint": 1, "wrong": 2, "skip": 3})
            errors += ["browser: " + x for x in probs]
            pg.click("#submitBtn")
            pg.wait_for_timeout(300)
            if not pg.locator("#scorecard.show").count():
                pg.click("#submitBtn")
                pg.wait_for_timeout(300)
            if not pg.locator("#scorecard.show").count():
                errors.append("browser: submitting did not show the scorecard")
            else:
                raw = pg.locator("#ringRaw").inner_text().strip()
                if raw != f"{N - 2}/{N - 1}":
                    errors.append(f"browser: score shows {raw}, expected {N - 2}/{N - 1} (Q2 wrong, Q3 skipped)")
                if "Next set" not in pg.locator("#levelBox").inner_text():
                    errors.append("browser: level preview missing")
                if pg.locator(".exp").count() < N:
                    errors.append("browser: not every explanation unlocked")
                text = pg.locator("#resultsText").input_value()
                try:
                    codes, info = parse_results(text, meta)
                    expect = {n: ("c", False) for n in range(1, N + 1)}
                    expect.update({1: ("c", True), 2: ("w", False), 3: ("s", False)})
                    bad = [n for n in expect if codes.get(n) != expect[n]]
                    if bad or info["source"] != "code":
                        errors.append(f"browser: results CODE round-trip failed on Q{bad}")
                    wrapped = "\n".join(text[i:i + 76] for i in range(0, len(text), 76))
                    c2, _ = parse_results("Edited by hand\n" + wrapped.replace("CODE", "CODE\n "), meta)
                    if c2 != codes:
                        errors.append("browser: CODE does not survive line wrapping")
                    mailto = len(urllib.parse.quote(text))
                    notes.append(f"results email body {len(text)} chars ({mailto} encoded)")
                    if mailto > 8000:
                        errors.append(f"browser: results email is long for a mailto link ({mailto} chars encoded)")
                except ValueError as e:
                    errors.append(f"browser: results text unreadable: {e}")
            # answers survive a reload, and nothing is revealed
            ctx2 = b.new_context(viewport={"width": 420, "height": 900})
            p2 = ctx2.new_page()
            p2.on("pageerror", lambda e: perr.append(str(e)))
            p2.goto(url, wait_until="load")
            q = next((q for q in meta["QUESTIONS"] if q["parts"][0]["type"] == "choice"), None)
            if q:
                p2.evaluate("""(n) => { const q = QUESTIONS.find(x => x.n === n);
                  const r = [...document.getElementsByName(`f-${n}-0`)].find(r => r.value === q.parts[0].correct); r.click(); }""", q["n"])
                p2.wait_for_timeout(1500)
                p2.reload(wait_until="load")
                p2.wait_for_timeout(300)
                kept = p2.evaluate("""(n) => { const q = QUESTIONS.find(x => x.n === n);
                  const r = [...document.getElementsByName(`f-${n}-0`)].find(r => r.value === q.parts[0].correct); return !!(r && r.checked); }""", q["n"])
                if not kept:
                    errors.append("browser: an answer did not survive a reload")
                if p2.locator("#scorecard.show").count():
                    errors.append("browser: reload revealed the answers")
            if perr:
                errors.append("browser: page errors: " + "; ".join(perr[:5]))
            b.close()
    finally:
        srv.terminate()


def rule_agreement(errors):
    tpl = open(os.path.join(REPO, "_template.html"), encoding="utf-8").read()
    m = re.search(r"function nextLevel\(level, pct, prevPct\)\{.*?\n\}", tpl, re.S)
    if not m:
        errors.append("template: nextLevel() not found")
        return
    grid = [(lv, i / 40, pv) for lv in range(1, 6) for i in range(41)
            for pv in (None, 0.4, 0.55, 0.6, 0.7, 0.75, 0.8, 0.9)]
    js = m.group(0) + "\nconst g = " + json.dumps(grid) + ";\nprocess.stdout.write(JSON.stringify(g.map(x => nextLevel(x[0], x[1], x[2]))));"
    r = subprocess.run(["node", "-"], input=js, capture_output=True, text=True, timeout=60)
    js_res = json.loads(r.stdout)
    py_res = [next_level(lv, pct, pv) for lv, pct, pv in grid]
    if js_res != py_res:
        errors.append("level rule in the page and in tools/sat.py disagree")


def cmd_check(a):
    path = page_path(a.page)
    meta = extract(path)
    plan = json.load(open(a.plan, encoding="utf-8")) if a.plan else None
    errors, warns, notes = [], [], []
    fname_date = os.path.basename(path)[:10]
    d = parse_date(fname_date)
    if meta["DATE_KEY"] != fname_date:
        errors.append(f"DATE_KEY {meta['DATE_KEY']} does not match the file name")
    if plain(meta["DATE_LABEL"]) != long_label(d):
        errors.append(f"DATE_LABEL is {meta['DATE_LABEL']!r}, expected {long_label(d)!r}")
    Q = meta["QUESTIONS"]
    if [q["n"] for q in Q] != list(range(1, len(Q) + 1)):
        errors.append("questions must be numbered 1..N in order")
    if len(Q) != 40:
        errors.append(f"{len(Q)} questions; expected 40")
    sets = [q["set"] for q in Q]
    if sets != sorted(sets):
        errors.append("sets must run A..H in order, each set contiguous")
    if any(q["set"] in "ABCD" for q in Q[20:]) or any(q["set"] in "EFGH" for q in Q[:20]):
        errors.append("Q1-20 must be Math (sets A-D) and Q21-40 Reading & Writing (sets E-H)")
    for q in Q:
        tag = f"Q{q['n']}"
        if q["set"] not in DOMAINS:
            errors.append(f"{tag}: unknown set {q['set']}")
        if q.get("lvl") not in ("E", "M", "H"):
            errors.append(f"{tag}: lvl must be E, M or H")
        if not q.get("skill"):
            errors.append(f"{tag}: missing skill")
        if not plain(q.get("hint")):
            errors.append(f"{tag}: missing hint")
        if not plain(q.get("exp")):
            errors.append(f"{tag}: missing explanation")
        elif "Strategy" not in q["exp"] or "Common mistake" not in q["exp"]:
            warns.append(f"{tag}: explanation lacks a Strategy or Common mistake note")
        if len(q["parts"]) != 1:
            warns.append(f"{tag}: has {len(q['parts'])} parts; SAT questions should have one")
        for p in q["parts"]:
            if not str(p.get("label", "")).strip().endswith("?"):
                errors.append(f"{tag}: label must be a full question ending in '?'")
            if p["type"] == "choice":
                o = p.get("options") or []
                if len(o) != 4 or len(set(o)) != 4:
                    errors.append(f"{tag}: needs 4 different options")
                if p.get("correct") not in o:
                    errors.append(f"{tag}: correct answer is not one of the options")
                if any('"' in x or re.search(r"<[A-Za-z/!]", x) for x in o):
                    errors.append(f"{tag}: an option contains a double quote or an HTML tag")
            elif p["type"] == "num":
                if not isinstance(p.get("correct"), (int, float)):
                    errors.append(f"{tag}: numeric answer is not a number")
                if isinstance(p.get("correct"), (int, float)) and p["correct"] < 0:
                    warns.append(f"{tag}: negative numeric answer; check the Unicode minus pitfall")
            elif p["type"] not in ("text", "self"):
                errors.append(f"{tag}: unknown part type {p['type']}")
    tips = meta.get("TIPS") or {}
    if len(tips.get("math") or []) < 3 or len(tips.get("ela") or []) < 3 or not tips.get("test"):
        errors.append("TIPS needs 3 math tips, 3 ela tips and a test line")
    # never repeat a question word for word; avoid repeating tips
    seen, seen_tips = {}, set()
    for p in pages():
        if p == os.path.basename(path):
            continue
        m = extract(p)
        for q in m["QUESTIONS"]:
            seen[plain(q["prompt"]).lower()[:140]] = f"{m['DATE_KEY']} Q{q['n']}"
        for k in ("math", "ela"):
            seen_tips |= {plain(t.get("t")).lower() for t in ((m.get("TIPS") or {}).get(k) or [])}
    for q in Q:
        key = plain(q["prompt"]).lower()[:140]
        if key in seen and len(key) >= 20:
            errors.append(f"Q{q['n']} repeats {seen[key]} word for word")
    for k in ("math", "ela"):
        for t in tips.get(k) or []:
            if plain(t.get("t")).lower() in seen_tips:
                warns.append(f"tip '{plain(t.get('t'))}' was used before")
    if plan:
        if plan["date"] != meta["DATE_KEY"]:
            errors.append("plan is for a different date")
        if int(meta.get("TOPIC_DAY") or 0) != plan["topic_day"]:
            errors.append(f"TOPIC_DAY should be {plan['topic_day']}")
        if level_state(meta) != plan["level_state"]:
            errors.append(f"LEVEL_STATE should be: {plan['level_state_js']}")
        for sec, sets in SECTIONS.items():
            sp = plan["sections"][sec]
            qs = [q for q in Q if q["set"] in sets]
            mix = {L: sum(1 for q in qs if q.get("lvl") == L) for L in "EMH"}
            if mix != sp["mix"]:
                errors.append(f"{sec}: difficulty mix {mix}, plan says {sp['mix']}")
            dom = {s: sum(1 for q in qs if q["set"] == s) for s in sets}
            if dom != sp["domains"]:
                errors.append(f"{sec}: questions per domain {dom}, plan says {sp['domains']}")
    idx = open(os.path.join(REPO, "index.html"), encoding="utf-8").read()
    if f'file:"{os.path.basename(path)}"' not in idx:
        errors.append("index.html does not list this page")
    rule_agreement(errors)
    if not a.no_browser:
        try:
            browser_test(path, meta, errors, notes)
        except Exception as e:  # report, don't crash
            errors.append(f"browser test could not run: {e}")
    print(json.dumps({"page": os.path.basename(path), "ok": not errors, "errors": errors,
                      "warnings": warns, "notes": notes}, indent=2, ensure_ascii=False))
    sys.exit(0 if not errors else 1)


# ---------------------------------------------------------------- email
LINK_BOX = ('<div style="border:2px solid #1155cc;border-radius:8px;padding:12px 14px;margin:16px 0">'
            '<a href="{url}" style="color:#1155cc;font-size:16px;font-weight:bold;text-decoration:underline">{url}</a></div>')


def esc(s):
    return html.escape(s, quote=False)


def verdict(s):
    nxt, lv = s["next"], s["level"]
    if nxt > lv:
        return f"moving up to Level {nxt} ({LEVEL_NAMES[nxt]})"
    if nxt < lv:
        return f"easing to Level {nxt} ({LEVEL_NAMES[nxt]}) for now"
    return f"staying at Level {lv} ({LEVEL_NAMES[lv]})"


def cmd_email(a):
    meta = extract(a.page)
    res = json.load(open(a.results, encoding="utf-8")) if a.results else None
    d = parse_date(meta["DATE_KEY"])
    url = SITE + meta["file"]
    ls = level_state(meta)
    tips = meta.get("TIPS") or {}
    subject = f"SAT practice — {short_label(d)}: Math Level {ls['math']['level']}, R&W Level {ls['ela']['level']}"
    intro = [f"Your SAT practice for {long_label(d)} is ready."]
    recap_txt, recap_html = [], []
    if res:
        rd = parse_date(res["date"])
        for sec in ("math", "ela"):
            s = res["sections"][sec]
            hint_bit = f" ({s['eff']:g} counting hints)" if s["hints"] else ""
            line = f"{SECTION_LABEL[sec]}: {s['right']}/{s['n']}{hint_bit} on the {short_label(rd)} set, {verdict(s)}."
            recap_txt.append("- " + line)
            recap_html.append(f"<li>{esc(line)}</li>")
        skills = []
        for sec in ("math", "ela"):
            for x in res["retest"][sec][:3]:
                if x["skill"] and x["skill"] not in skills:
                    skills.append(x["skill"])
        if skills:
            back = "Today also brings back a few things to try again: " + "; ".join(skills[:5]) + "."
            recap_txt.append(back)
            recap_html.append(f"</ul><p>{esc(back)}</p><ul>")
    focus = f"Today's focus: {plain(meta['TOPIC_NAME'])}"
    how = ('How it works: 20 Math + 20 Reading & Writing questions, about 55 minutes. Desmos is fine on math. '
           'A hint is there if you are stuck, but a right answer after a hint counts half toward your level. '
           '"Check my work" unlocks every explanation, and your answers save if you stop and come back. '
           'When you finish, tap "Email my results" and press send. Tomorrow\'s set is built from it.')
    def tip_lines(k):
        return [f"{i + 1}. {plain(t.get('t'))} {plain(t.get('b'))}" for i, t in enumerate(tips.get(k) or [])]
    body = ["Hi D,", "", *intro, ""]
    if recap_txt:
        body += recap_txt + [""]
    body += [focus, "", "Open your set here:", url, "", how, "", "TODAY'S TRICKS & TIPS", "", "Math",
             *tip_lines("math"), "", "Reading & Writing", *tip_lines("ela"), "",
             f"Test day: {plain(tips.get('test'))}", "", "Good luck!"]
    hb = [f"<p>Hi D,</p><p>{esc(intro[0])}</p>"]
    if recap_html:
        hb.append("<ul>" + "".join(recap_html) + "</ul>")
    hb.append(f"<p><b>{esc(focus)}</b></p><p>Open your set here:</p>" + LINK_BOX.format(url=html.escape(url)))
    hb.append(f"<p>{esc(how)}</p><h3>Today's tricks &amp; tips</h3>")
    for k, lab in (("math", "Math"), ("ela", "Reading &amp; Writing")):
        hb.append(f"<p><b>{lab}</b></p><ol>" + "".join(
            f"<li><b>{esc(plain(t.get('t')))}</b> {esc(plain(t.get('b')))}</li>" for t in (tips.get(k) or [])) + "</ol>")
    hb.append(f"<p><b>Test day:</b> {esc(plain(tips.get('test')))}</p><p>Good luck!</p>")
    out({"to": ["dhilan403@gmail.com"], "subject": subject, "body": "\n".join(body),
         "htmlBody": "".join(hb).replace("<ul></ul>", "")}, a.out)


def cmd_reminder(a):
    meta = extract(a.page)
    d = parse_date(meta["DATE_KEY"])
    url = SITE + meta["file"]
    subject = f"SAT practice — your {d:%A} set is still open"
    lines = [
        "Hi D,", "",
        f"Your SAT set from {long_label(d)} is still waiting for you. The next set comes as soon as this one is in, so nothing piles up.",
        "", url, "",
        "If you haven't finished it: your answers are saved, so you can pick up right where you left off.",
        'If you already pressed "Check my work": open the page again, tap "Email my results", then press send in your mail app. That last tap is the easy one to miss.',
        "", "Tonight or tomorrow is fine.",
    ]
    hb = (f"<p>Hi D,</p><p>{esc(lines[2])}</p>" + LINK_BOX.format(url=html.escape(url)) +
          f"<p>{esc(lines[6])}</p><p>{esc(lines[7])}</p><p>{esc(lines[9])}</p>")
    out({"to": ["dhilan403@gmail.com"], "subject": subject, "body": "\n".join(lines), "htmlBody": hb}, a.out)


# ---------------------------------------------------------------- misc
def cmd_today(a):
    n = now_et()
    out({"date": n.date().isoformat(), "label": long_label(n.date()), "time_et": n.strftime("%H:%M"),
         "weekday": n.strftime("%A")})


def cmd_latest(a):
    ps = pages()
    if not ps:
        out({"latest": None})
        return
    meta = extract(ps[-1])
    d = parse_date(meta["DATE_KEY"])
    today = now_et().date()
    out({"latest": meta["DATE_KEY"], "file": ps[-1], "url": SITE + ps[-1], "label": plain(meta["DATE_LABEL"]),
         "topic": plain(meta["TOPIC_NAME"]), "topic_day": meta.get("TOPIC_DAY"), "level_state": level_state(meta),
         "days_open": (today - d).days})


def cmd_status(a):
    ps = pages()
    st = {"last_run_utc": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
          "last_run_et": now_et().strftime("%Y-%m-%d %H:%M"),
          "outcome": a.outcome, "latest_set": ps[-1][:10] if ps else None}
    with open(os.path.join(REPO, "status.json"), "w", encoding="utf-8") as f:
        f.write(json.dumps(st, indent=2) + "\n")
    print(json.dumps(st))


def cmd_pushed(a):
    """Exit 0 only if GitHub's main is exactly this checkout's HEAD (i.e. the push really landed)."""
    def git(*args):
        r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, timeout=120)
        return r.returncode, (r.stdout + r.stderr).strip()
    _, branch = git("rev-parse", "--abbrev-ref", "HEAD")
    _, local = git("rev-parse", "HEAD")
    code, remote = git("ls-remote", "origin", "refs/heads/main")
    remote_sha = remote.split()[0] if code == 0 and remote else ""
    ok = bool(local) and local == remote_sha
    print(json.dumps({"ok": ok, "branch": branch, "local_head": local, "github_main": remote_sha or remote,
                      "hint": "" if ok else "GitHub does not have this commit. If branch is HEAD (detached), run "
                              "'git checkout -B main origin/main' BEFORE committing, or push with 'git push origin HEAD:main'."}))
    sys.exit(0 if ok else 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("today").set_defaults(f=cmd_today)
    sp.add_parser("latest").set_defaults(f=cmd_latest)
    x = sp.add_parser("extract"); x.add_argument("page"); x.set_defaults(f=lambda a: out(extract(a.page)))
    x = sp.add_parser("results"); x.add_argument("page"); x.add_argument("emails", nargs="+"); x.add_argument("--out"); x.set_defaults(f=cmd_results)
    x = sp.add_parser("plan"); x.add_argument("--date", required=True); x.add_argument("--results"); x.add_argument("--out"); x.set_defaults(f=cmd_plan)
    x = sp.add_parser("build"); x.add_argument("data"); x.add_argument("--date", required=True); x.set_defaults(f=cmd_build)
    x = sp.add_parser("check"); x.add_argument("page"); x.add_argument("--plan"); x.add_argument("--no-browser", action="store_true"); x.set_defaults(f=cmd_check)
    x = sp.add_parser("email"); x.add_argument("page"); x.add_argument("--results"); x.add_argument("--out"); x.set_defaults(f=cmd_email)
    x = sp.add_parser("reminder"); x.add_argument("page"); x.add_argument("--out"); x.set_defaults(f=cmd_reminder)
    x = sp.add_parser("status"); x.add_argument("--outcome", required=True); x.set_defaults(f=cmd_status)
    sp.add_parser("pushed").set_defaults(f=cmd_pushed)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
