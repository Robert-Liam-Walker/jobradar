"""Local dashboard: browse verdicts, mark applied/dismissed, read reasoning.
One tab per search (default + every config.NAME.yaml). Runs on 127.0.0.1 only."""
import json

from flask import Flask, abort, redirect, render_template_string, request, url_for

from . import config, db

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>jobradar</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#0f1115;--fg:#e6e6e6;--mut:#9aa0a6;--card:#171a21;--line:#262a33;--ap:#3fb950;--mb:#d29922;--sk:#8b949e}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,Segoe UI,Roboto,sans-serif}
main{max-width:1000px;margin:0 auto;padding:20px 16px}
a{color:#8ab4f8} h1{font-size:20px;margin:0 0 10px;display:flex;gap:14px;align-items:baseline}
h1 small{color:var(--mut);font-weight:400;font-size:13px}
nav.tabs{display:flex;gap:6px;margin:0 0 14px;flex-wrap:wrap} nav.tabs a{padding:5px 12px;border:1px solid var(--line);border-radius:999px;color:var(--mut);text-decoration:none;font-size:13px}
nav.tabs a.on{color:var(--fg);border-color:#8ab4f8;background:#151c2b}
form.f{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px;align-items:center}
select,input,button{background:var(--card);color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:5px 8px;font:inherit}
button{cursor:pointer} button.ap{border-color:var(--ap)} button.dm{border-color:#f85149} button.sv{border-color:var(--mb)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 16px;margin:0 0 10px}
.card.apply{border-left:4px solid var(--ap)} .card.maybe{border-left:4px solid var(--mb)} .card.skip{border-left:4px solid var(--sk);opacity:.85}
.card.applied{opacity:.6} .card.dismissed{opacity:.45}
header{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}
.badge{font-size:11px;font-weight:700;text-transform:uppercase;padding:2px 7px;border-radius:999px;color:#000;background:var(--sk)}
.badge.apply{background:var(--ap)} .badge.maybe{background:var(--mb)}
.st{font-size:11px;color:var(--mut);border:1px solid var(--line);padding:1px 6px;border-radius:999px}
.fit{font-weight:700;color:var(--mut)} .title{font-weight:600;font-size:16px;text-decoration:none} .title:hover{text-decoration:underline}
.company{color:var(--mut)} .meta{color:var(--mut);font-size:13px;margin:4px 0 6px}
.why{margin:0 0 6px} .cols{display:grid;grid-template-columns:1fr 1fr;gap:12px;font-size:14px} .cols ul{margin:4px 0 0;padding-left:18px}
.tip{margin:6px 0 0;font-size:14px;color:#c9d1d9} .acts{display:flex;gap:6px;margin-top:8px}
details summary{cursor:pointer;color:var(--mut);font-size:13px;margin-top:6px} pre{white-space:pre-wrap;font:13px/1.4 ui-monospace,Consolas,monospace;color:#c9d1d9;background:#0b0d11;padding:10px;border-radius:6px;max-height:420px;overflow:auto}
@media(max-width:640px){.cols{grid-template-columns:1fr}}
</style></head><body><main>
{% if searches|length > 1 %}<nav class="tabs">{% for s in searches %}<a class="{{ 'on' if s==search }}" href="{{ url_for('index') }}?search={{ s }}">{{ s }}</a>{% endfor %}</nav>{% endif %}
<h1>jobradar{% if search != default_search %} · {{ search }}{% endif %} <small id="counts">{{ counts.apply }} apply · {{ counts.maybe }} maybe · {{ counts.skip }} skip · {{ counts.unjudged }} unjudged · {{ counts.total }} total</small></h1>
<form class="f" method="get">
  <input type="hidden" name="search" value="{{ search }}">
  <select name="verdict"><option value="">apply+maybe</option>{% for v in ['apply','maybe','skip'] %}<option value="{{v}}" {{ 'selected' if v==f.verdict }}>{{v}}</option>{% endfor %}<option value="all" {{ 'selected' if f.verdict=='all' }}>all judged</option></select>
  <select name="status"><option value="new" {{ 'selected' if f.status=='new' }}>new</option><option value="saved" {{ 'selected' if f.status=='saved' }}>saved</option><option value="applied" {{ 'selected' if f.status=='applied' }}>applied</option><option value="dismissed" {{ 'selected' if f.status=='dismissed' }}>dismissed</option><option value="" {{ 'selected' if f.status=='' }}>any status</option></select>
  <input name="q" placeholder="search title/company" value="{{ f.q }}">
  <input name="minfit" type="number" min="0" max="100" placeholder="min fit" value="{{ f.minfit }}" style="width:80px">
  <button>filter</button>
</form>
{% for r in rows %}
<article class="card {{ r.verdict }} {{ r.status }}" id="job-{{ r.id }}">
  <header>
    <span class="badge {{ r.verdict }}">{{ r.verdict }}</span><span class="fit">{{ r.fit_score }}</span>
    <a class="title" href="{{ r.url }}" target="_blank" rel="noopener">{{ r.title }}</a>
    <span class="company">{{ r.company }}</span>
    {% if r.status != 'new' %}<span class="st">{{ r.status }}</span>{% endif %}
  </header>
  <div class="meta">{{ r.location or 'location n/a' }} · posted {{ r.posted_at or '?' }} · {{ r.source }}{% if r.salary %} · {{ r.salary }}{% endif %} · prefilter {{ r.prefilter_score }} ({{ r.prefilter_reason }}) · id {{ r.id }}</div>
  <p class="why">{{ r.reasoning }}</p>
  <div class="cols"><div><b>Matches</b><ul>{% for m in r.mp %}<li>{{ m }}</li>{% endfor %}</ul></div><div><b>Red flags</b><ul>{% for m in r.rf %}<li>{{ m }}</li>{% endfor %}</ul></div></div>
  {% if r.tailoring_tip %}<p class="tip"><b>Tailor:</b> {{ r.tailoring_tip }}</p>{% endif %}
  <details><summary>full posting</summary><pre>{{ r.description }}</pre></details>
  <form class="acts" method="post" action="{{ url_for('set_status', jid=r.id) }}?{{ qs }}">
    <button class="ap" name="status" value="applied">applied</button>
    <button class="sv" name="status" value="saved">save</button>
    <button class="dm" name="status" value="dismissed">dismiss</button>
    <button name="status" value="new">reset</button>
  </form>
</article>
{% else %}<p class="meta">nothing matches these filters.</p>{% endfor %}
</main>
{% raw %}<script>
// Mark applied/saved/dismissed/reset without reloading, so the page keeps its
// scroll position. Without JS the form posts normally and the server redirects.
document.addEventListener("submit", function (e) {
  var form = e.target.closest("form.acts");
  if (!form) return;
  e.preventDefault();
  var st = (e.submitter && e.submitter.value) || "new";
  var buttons = form.querySelectorAll("button");
  buttons.forEach(function (b) { b.disabled = true; });
  fetch(form.action, {
    method: "POST",
    headers: { "X-Requested-With": "fetch" },
    body: new URLSearchParams({ status: st })
  }).then(function (r) {
    if (!r.ok) throw new Error(r.status);
    return r.json();
  }).then(function (d) {
    var card = form.closest("article.card");
    card.classList.remove("applied", "dismissed", "saved");
    if (d.status !== "new") card.classList.add(d.status);
    var pill = card.querySelector("header .st");
    if (d.status === "new") {
      if (pill) pill.remove();
    } else {
      if (!pill) {
        pill = document.createElement("span");
        pill.className = "st";
        card.querySelector("header").appendChild(pill);
      }
      pill.textContent = d.status;
    }
    var c = document.getElementById("counts");
    if (c && d.counts) {
      c.textContent = d.counts.apply + " apply · " + d.counts.maybe + " maybe · " +
        d.counts.skip + " skip · " + d.counts.unjudged + " unjudged · " +
        d.counts.total + " total";
    }
    buttons.forEach(function (b) { b.disabled = false; });
  }).catch(function () {
    buttons.forEach(function (b) { b.disabled = false; });
    form.submit();
  });
});
</script>{% endraw %}
</body></html>"""


def _counts(con) -> dict:
    c = {k: con.execute("SELECT COUNT(*) FROM jobs WHERE verdict=? AND status='new'", (k,)).fetchone()[0]
         for k in ("apply", "maybe", "skip")}
    c["unjudged"] = con.execute("SELECT COUNT(*) FROM jobs WHERE prefilter_pass=1 AND verdict IS NULL").fetchone()[0]
    c["total"] = con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    return c


def create_app() -> Flask:
    app = Flask(__name__)

    def _search():
        s = request.args.get("search") or config.search()
        if s not in config.list_searches():
            abort(404, f"no such search '{s}'")
        return s

    @app.get("/")
    def index():
        search = _search()
        f = {"verdict": request.args.get("verdict", ""), "status": request.args.get("status", "new"),
             "q": request.args.get("q", ""), "minfit": request.args.get("minfit", "")}
        where, args = [], []
        if f["verdict"] == "all":
            where.append("verdict IS NOT NULL")
        elif f["verdict"]:
            where.append("verdict = ?"); args.append(f["verdict"])
        else:
            where.append("verdict IN ('apply','maybe')")
        if f["status"]:
            where.append("status = ?"); args.append(f["status"])
        if f["q"]:
            where.append("(title LIKE ? OR company LIKE ?)"); args += [f"%{f['q']}%"] * 2
        if f["minfit"]:
            where.append("fit_score >= ?"); args.append(int(f["minfit"]))
        with db.connect(search) as con:
            rows = [dict(r) for r in con.execute(
                f"SELECT * FROM jobs WHERE {' AND '.join(where)} ORDER BY CASE verdict WHEN 'apply' THEN 0 WHEN 'maybe' THEN 1 ELSE 2 END, fit_score DESC, judged_at DESC LIMIT 300", args)]
            counts = _counts(con)
        for r in rows:
            r["mp"] = json.loads(r.get("match_points") or "[]")
            r["rf"] = json.loads(r.get("red_flags") or "[]")
        qs = request.query_string.decode()
        if "search=" not in qs:
            qs = f"search={search}" + ("&" + qs if qs else "")
        return render_template_string(PAGE, rows=rows, counts=counts, f=f, qs=qs, search=search,
                                      searches=config.list_searches(), default_search=config.DEFAULT_SEARCH)

    @app.post("/job/<jid>/status")
    def set_status(jid):
        search = _search()
        st = request.form.get("status", "new")
        if st not in ("new", "applied", "dismissed", "saved"):
            return "bad status", 400
        with db.connect(search) as con:
            con.execute("UPDATE jobs SET status=?, status_at=? WHERE id=?", (st, db.now(), jid))
            counts = _counts(con)
        if request.headers.get("X-Requested-With") == "fetch":
            return {"status": st, "counts": counts}
        return redirect(url_for("index") + "?" + request.query_string.decode())

    return app


def serve(port: int):
    create_app().run(host="127.0.0.1", port=port, debug=False)
