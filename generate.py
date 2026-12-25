"""Draws dark.svg and light.svg from config.json, a photo and live GitHub stats.

python generate.py          real stats (needs GITHUB_TOKEN)
python generate.py --demo   sample stats, no network
"""
import calendar, io, json, os, random, sys, time, urllib.error, urllib.request
from datetime import date
from html import escape
from PIL import Image, ImageDraw, ImageOps

API = "https://api.github.com"
ART_COLS, CHAR_W, LINE_H, FONT = 42, 8.4, 17, 14
RAMP = " .`':,;!|i=+jlkmgN%HM@"  # light to dense
THEMES = {
    "dark": dict(bg="#161b22", text="#c9d1d9", key="#ffa657", value="#a5d6ff",
                 dots="#616e7f", add="#3fb950", rem="#f85149"),
    "light": dict(bg="#f6f8fa", text="#24292f", key="#953800", value="#0a3069",
                  dots="#afb8c1", add="#1a7f37", rem="#cf222e"),
}


# ---------- GitHub ----------
def request(path, body=None):
    req = urllib.request.Request(
        API + path, data=json.dumps(body).encode() if body else None,
        headers={"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],
                 "Accept": "application/vnd.github+json", "User-Agent": "profile-card"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return r.status, json.loads(raw) if raw else None


def graphql(query, **variables):
    data = request("/graphql", {"query": query, "variables": variables})[1]
    if data.get("errors"):
        sys.exit("GitHub error: " + data["errors"][0]["message"])
    return data["data"]["user"]


def line_counts(repos, login):
    """Lines added/removed by you in your own repos. GitHub computes these
    in the background and answers 202 until they are ready."""
    added = removed = 0
    pending = list(repos)
    for attempt in range(6):
        waiting = []
        for repo in pending:
            try:
                status, data = request(f"/repos/{repo}/stats/contributors")
            except urllib.error.HTTPError as e:
                print(f"Skipping {repo}: HTTP {e.code}")
                continue
            if status == 202:
                waiting.append(repo)
            for person in (data if status == 200 and data else []):
                if (person.get("author") or {}).get("login", "").lower() == login.lower():
                    added += sum(w["a"] for w in person["weeks"])
                    removed += sum(w["d"] for w in person["weeks"])
        pending = waiting
        if not pending:
            break
        time.sleep(10)
    if pending:
        print("Line counts not ready yet for:", ", ".join(pending))
    return added, removed


def fetch_stats(login):
    repos, stars, cursor = [], 0, None
    while True:
        u = graphql("""query($l:String!,$c:String){user(login:$l){
          createdAt avatarUrl(size:460) followers{totalCount}
          repositoriesContributedTo(contributionTypes:[COMMIT,PULL_REQUEST,REPOSITORY]){totalCount}
          repositories(first:100,after:$c,ownerAffiliations:OWNER,privacy:PUBLIC){
            totalCount pageInfo{hasNextPage endCursor}
            nodes{nameWithOwner isFork stargazerCount}}}}""", l=login, c=cursor)
        if not u:
            sys.exit(f"No GitHub user called {login}")
        page = u["repositories"]
        for r in page["nodes"]:
            stars += r["stargazerCount"]
            if not r["isFork"]:
                repos.append(r["nameWithOwner"])
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]
    created = date.fromisoformat(u["createdAt"][:10])
    commits = 0
    for year in range(created.year, date.today().year + 1):
        commits += graphql("""query($l:String!,$f:DateTime!,$t:DateTime!){user(login:$l){
          contributionsCollection(from:$f,to:$t){totalCommitContributions}}}""",
          l=login, f=f"{year}-01-01T00:00:00Z", t=f"{year}-12-31T23:59:59Z"
        )["contributionsCollection"]["totalCommitContributions"]
    added, removed = line_counts(repos, login)
    return dict(created=created, avatar=u["avatarUrl"], repos=page["totalCount"],
                contributed=u["repositoriesContributedTo"]["totalCount"], stars=stars,
                commits=commits, followers=u["followers"]["totalCount"],
                added=added, removed=removed)


# ---------- Picture ----------
def placeholder():
    """A small ringed planet, used by --demo when there is no photo."""
    img = Image.new("L", (420, 500), 0)
    d = ImageDraw.Draw(img)
    for i in range(130, 0, -1):
        o = (130 - i) * 0.35
        d.ellipse([210-i-o, 250-i-o, 210+i-o, 250+i-o], fill=int(60 + 195 * (1 - i/130)))
    ring = Image.new("L", img.size, 0)
    r = ImageDraw.Draw(ring)
    r.ellipse([15, 205, 405, 295], outline=230, width=17)
    r.rectangle([88, 190, 332, 248], fill=0)
    ring = ring.rotate(18, center=(210, 250))
    img.paste(ring, mask=ring.point(lambda v: 255 if v else 0))
    for x, y in [(50, 60), (350, 90), (90, 430), (380, 420), (250, 45), (200, 465)]:
        d.ellipse([x-6, y-6, x+6, y+6], fill=200)
    return img


def load_picture(cfg, stats, demo):
    if os.path.exists(cfg.get("photo") or ""):
        img = Image.open(cfg["photo"])
    elif demo:
        return placeholder()
    else:
        with urllib.request.urlopen(stats["avatar"], timeout=30) as r:
            img = Image.open(io.BytesIO(r.read()))
    return ImageOps.exif_transpose(img).convert("RGBA")


def ascii_art(img, rows, light):
    # Transparent areas stay blank in both themes
    if img.mode == "RGBA":
        flat = Image.new("RGBA", img.size, "white" if light else "black")
        flat.alpha_composite(img)
        img, invert = flat.convert("L"), light
    else:
        invert = False
    img = ImageOps.fit(img, (round(ART_COLS * CHAR_W), rows * LINE_H))
    img = ImageOps.autocontrast(img.resize((ART_COLS, rows), Image.LANCZOS), cutoff=1)
    if invert:
        img = ImageOps.invert(img)
    px = img.load()
    return ["".join(RAMP[px[x, y] * (len(RAMP) - 1) // 255] for x in range(ART_COLS))
            for y in range(rows)]


def read_art(path):
    """Ready-made ASCII art from a text file, padded to a rectangle."""
    with open(path, encoding="utf-8") as f:
        rows = f.read().rstrip("\n").split("\n")
    cols = max(map(len, rows))
    return [row.ljust(cols) for row in rows]


def color_runs(row, colors):
    """Split a row where its color changes. In the color file, r is red and
    o is orange; anything else is the normal text color."""
    runs = []
    for ch, mark in zip(row, colors.ljust(len(row))):
        name = {"r": "rem", "o": "key"}.get(mark, "text")
        if runs and runs[-1][1] == name:
            runs[-1][0] += ch
        else:
            runs.append([ch, name])
    return [(t.replace(" ", "\u00a0"), name) for t, name in runs]


def snowfall(art, x, y, cw, ch):
    """Animated flakes, clipped to the open sky so they never cross the drawing."""
    rows, cols = len(art), len(art[0])
    clear = lambda r, c: all(art[j][i] == " " for j in range(max(r - 1, 0), min(r + 2, rows))
                             for i in range(max(c - 1, 0), min(c + 2, cols)))
    sky, todo = set(), [(0, c) for c in range(cols)]
    while todo:
        r, c = todo.pop()
        if 0 <= r < rows and 0 <= c < cols and (r, c) not in sky and clear(r, c):
            sky.add((r, c))
            todo += [(r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)]
    path = ""
    for r in range(rows):
        c = 0
        while c < cols:
            start = c
            while (r, c) in sky:
                c += 1
            if c > start:
                path += f"M{x + start * cw:.1f} {y + r * ch:.1f}h{(c - start) * cw:.1f}v{ch + .1:.1f}h-{(c - start) * cw:.1f}z"
            c += 1
    w, h, rnd = cols * cw, rows * ch, random.Random(7)  # fixed seed: same flakes every day
    css = f"@keyframes fall{{to{{transform:translateY({h:.1f}px)}}}}@keyframes sway{{to{{transform:translateX(7px)}}}}"
    body = ""
    # far, middle, near: bigger flakes fall faster. Each layer is stacked twice so the loop is seamless
    for i, (count, glyphs, size, secs, fade) in enumerate(
            [(110, ".", 9, 26, .5), (75, "*+", 9, 17, .7), (38, "*", 13, 11, .95)]):
        flakes = [(x + rnd.uniform(0, w - 7), y + rnd.uniform(0, h), rnd.choice(glyphs)) for _ in range(count)]
        dots = "".join(f'<text x="{fx:.1f}" y="{fy + k * h:.1f}">{ch_}</text>' for k in (-1, 0) for fx, fy, ch_ in flakes)
        css += (f".s{i}{{animation:fall {secs}s linear infinite;opacity:{fade}}}.s{i} text{{font-size:{size}px}}"
                f".w{i}{{animation:sway {3 + i}s ease-in-out infinite alternate}}")
        body += f'<g class="w{i}"><g class="s{i} text">{dots}</g></g>'
    css += "@media(prefers-reduced-motion:reduce){g{animation:none!important}}"
    return f'<style>{css}</style><clipPath id="sky"><path d="{path}"/></clipPath><g clip-path="url(#sky)">{body}</g>'


# ---------- Text ----------
def elapsed(start, end):
    months = (end.year - start.year) * 12 + end.month - start.month
    if end.day < start.day:
        months -= 1
    y, m = divmod(start.year * 12 + start.month - 1 + months, 12)
    anchor = date(y, m + 1, min(start.day, calendar.monthrange(y, m + 1)[1]))
    parts = [(months // 12, "year"), (months % 12, "month"), ((end - anchor).days, "day")]
    return ", ".join(f"{n} {unit}{'' if n == 1 else 's'}" for n, unit in parts)


def length(segs):
    return sum(len(t) for t, _ in segs)


def field(key, value, width):
    """'Key: ..... value' padded with dots to exactly `width`."""
    value = value if isinstance(value, list) else [(str(value), "value")]
    gap = max(width - len(key) - 1 - length(value), 3)
    return [(key, "key"), (":", "text"), (" " + "." * (gap - 2) + " ", "dots")] + value


def build_lines(cfg, s):
    start = date.fromisoformat(cfg["birthday"]) if cfg.get("birthday") else s["created"]
    up = elapsed(start, date.today())
    sections = [(sec.get("heading", ""), [
        [r[0], str(r[1]).replace("{uptime}", up).replace("{years}", up.split(",")[0])] if r else [] for r in sec["rows"]])
        for sec in cfg["sections"]]
    rows = [r for _, rs in sections for r in rs if r]
    n = lambda k: f"{s[k]:,}"
    repo_val = [(n("repos"), "value"), (" {", "text"), ("Contributed", "key"),
                (": ", "text"), (n("contributed"), "value"), ("}", "text")]
    loc_val = [(f"{s['added'] - s['removed']:,}", "value"), (" ( ", "text"),
               (n("added") + "++", "add"), (", ", "text"), (n("removed") + "--", "rem"), (" )", "text")]
    right = max(len("Followers") + len(n("followers")), len("Stars") + len(n("stars"))) + 7
    left = max(len("Repos") + 4 + length(repo_val), 32)
    width = max([60, left + right + 5, 26 + length(loc_val)]
                + [len(k) + len(v) + 6 for k, v in rows])
    left = width - right - 5

    def rule(label):
        return [(label + " ", "text"), ("-" + "—" * (width - len(label) - 5) + "-—-", "text")]

    def pair(a, av, b, bv):
        return [(". ", "dots")] + field(a, av, left) + [(" | ", "text")] + field(b, bv, right)

    lines = []
    for i, (heading, rs) in enumerate(sections):
        if i:
            lines.append([])
        lines.append(rule("- " + heading if heading else cfg["title"]))
        for r in rs:
            lines.append([(". ", "dots")] + field(r[0], r[1], width - 2) if r else [(".", "dots")])
    lines += [[], rule("- GitHub Stats"),
              pair("Repos", repo_val, "Stars", n("stars")),
              pair("Commits", n("commits"), "Followers", n("followers")),
              [(". ", "dots")] + field("Lines of Code", loc_val, width - 2)]
    return lines, width


def draw(theme, art, lines, width, pane=ART_COLS * CHAR_W, colors=None, snow=False):
    c, pad = THEMES[theme], 18
    info_x = pad + pane + 2 * CHAR_W
    # Art always fills the same width; finer art just uses smaller characters
    art_w = pane / len(art[0])
    art_h = art_w * LINE_H / CHAR_W
    line_h = min(max(LINE_H, len(art) * art_h / len(lines)), 22)
    body = max(len(lines) * line_h, len(art) * art_h)
    w, h = info_x + width * CHAR_W + pad, round(body + 2 * pad)

    def text(x, row, segs, cw=CHAR_W, lh=line_h, cls=""):
        # textLength keeps columns aligned whichever monospace font the viewer has
        spans = "".join(f'<tspan class="{cl}">{escape(t)}</tspan>' for t, cl in segs)
        return (f'<text x="{x:.1f}" y="{pad + (row + 0.76) * lh:.1f}"{cls} textLength="{length(segs) * cw:.1f}" '
                f'lengthAdjust="spacingAndGlyphs">{spans}</text>').replace("\u0020\u0020", "\u00a0\u00a0")

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.0f}" height="{h}" '
           f'viewBox="0 0 {w:.0f} {h}" role="img">',
           f'<style>text{{font:{FONT}px Consolas,Menlo,"DejaVu Sans Mono",monospace;white-space:pre}}'
           + "".join(f".{k}{{fill:{v}}}" for k, v in c.items() if k != "bg")
           + f".art{{font-size:{FONT * art_w / CHAR_W:.2f}px}}</style>",
           f'<rect width="100%" height="100%" rx="15" fill="{c["bg"]}"/>']
    if snow:
        out.append(snowfall(art, pad, pad, art_w, art_h))
    out += [text(pad, i, color_runs(row, colors[i] if colors else ""), art_w, art_h, ' class="art"')
            for i, row in enumerate(art)]
    out += [text(info_x, i, segs) for i, segs in enumerate(lines) if segs]
    with open(f"{theme}.svg", "w", encoding="utf-8") as f:
        f.write("\n".join(out + ["</svg>\n"]))


def main():
    demo = "--demo" in sys.argv
    with open("config.json", encoding="utf-8") as f:
        cfg = json.load(f)
    if demo:
        stats = dict(created=date(2021, 3, 14), repos=24, contributed=31, stars=58,
                     commits=1204, followers=37, added=98765, removed=12345)
    else:
        login = cfg.get("username") or os.environ.get("GITHUB_REPOSITORY_OWNER")
        if not login or not os.environ.get("GITHUB_TOKEN"):
            sys.exit("Set username in config.json and the GITHUB_TOKEN variable, or use --demo")
        stats = fetch_stats(login)
    lines, width = build_lines(cfg, stats)
    files = cfg.get("art") or {}
    img = None if files else load_picture(cfg, stats, demo)
    for theme in THEMES:
        if files:
            draw(theme, read_art(files[theme]), lines, width, files.get("width", 353),
                 read_art(files["colors"]) if files.get("colors") else None,
                 cfg.get("snowfall", False))
            continue
        draw(theme, ascii_art(img, len(lines), theme == "light" and cfg.get("invert_photo_in_light_mode", True)), lines, width)


if __name__ == "__main__":
    main()
