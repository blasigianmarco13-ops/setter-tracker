#!/usr/bin/env python3
"""
Setter Tracker - backend HTTP + database SQLite (solo libreria standard Python).
Avvio:  python3 server.py   ->   http://localhost:8765
"""
import json
import csv
import io
import os
import datetime as dt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import db
from db import get_db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
PORT = int(os.environ.get("PORT", "8765"))

# Colonne numeriche di una rilevazione giornaliera.
METRICS = [
    "hours",              # ore lavorate (impegno)
    "contacts",           # contatti / DM / chiamate fatte (impegno)
    "conversations",      # conversazioni avviate (impegno)
    "followups",          # follow-up effettuati (impegno)
    "appointments_set",   # appuntamenti fissati (risultato)
    "appointments_shown", # appuntamenti presentati / show (risultato)
    "sales",              # vendite chiuse (risultato)
    "revenue",            # fatturato generato (risultato)
]


# --------------------------------------------------------------------------- #
# Database
# --------------------------------------------------------------------------- #
def init_db():
    conn = get_db()
    conn.executescript(
        f"""
        CREATE TABLE IF NOT EXISTS setters (
            id         {db.PK},
            name       TEXT NOT NULL,
            active     INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS entries (
            id                 {db.PK},
            setter_id          INTEGER NOT NULL REFERENCES setters(id) ON DELETE CASCADE,
            date               TEXT NOT NULL,
            hours              {db.REAL} NOT NULL DEFAULT 0,
            contacts           INTEGER NOT NULL DEFAULT 0,
            conversations      INTEGER NOT NULL DEFAULT 0,
            followups          INTEGER NOT NULL DEFAULT 0,
            appointments_set   INTEGER NOT NULL DEFAULT 0,
            appointments_shown INTEGER NOT NULL DEFAULT 0,
            sales              INTEGER NOT NULL DEFAULT 0,
            revenue            {db.REAL} NOT NULL DEFAULT 0,
            notes              TEXT NOT NULL DEFAULT '',
            UNIQUE(setter_id, date)
        );
        CREATE INDEX IF NOT EXISTS idx_entries_setter ON entries(setter_id, date);
        """
    )
    conn.commit()
    # Inserisce dati demo solo al primissimo avvio (DB vuoto).
    if conn.execute("SELECT COUNT(*) c FROM setters").fetchone()["c"] == 0:
        seed_demo(conn)
    conn.close()


def seed_demo(conn):
    import random
    random.seed(7)
    now = dt.datetime.now().isoformat()
    demo = [
        ("Marco Rossi", 1.0),      # performer in crescita
        ("Giulia Bianchi", 0.85),  # stabile
        ("Luca Verdi", 0.6),       # in calo
    ]
    for name, factor in demo:
        cur = conn.execute(
            "INSERT INTO setters(name, active, created_at) VALUES (?,1,?)", (name, now)
        )
        sid = cur.lastrowid
        today = dt.date.today()
        for d in range(56, 0, -1):  # ultime 8 settimane
            day = today - dt.timedelta(days=d)
            if day.weekday() >= 5:   # salta weekend
                continue
            # trend: chi ha factor alto migliora nel tempo, chi basso peggiora
            progress = 1.0 + (56 - d) / 56.0 * (factor - 0.75)
            base = factor * progress
            hours = round(max(2, random.gauss(6, 1) * base), 1)
            contacts = max(0, int(random.gauss(60, 12) * base))
            conversations = max(0, int(contacts * random.uniform(0.25, 0.4)))
            followups = max(0, int(random.gauss(15, 5) * base))
            aset = max(0, int(conversations * random.uniform(0.18, 0.32)))
            ashown = max(0, int(aset * random.uniform(0.6, 0.85)))
            sales = max(0, int(ashown * random.uniform(0.2, 0.45)))
            revenue = round(sales * random.uniform(800, 1500), 2)
            conn.execute(
                f"""INSERT INTO entries(setter_id,date,{','.join(METRICS)},notes)
                    VALUES (?,?,{','.join(['?']*len(METRICS))},'')""",
                [sid, day.isoformat(), hours, contacts, conversations,
                 followups, aset, ashown, sales, revenue],
            )
    conn.commit()


# --------------------------------------------------------------------------- #
# Logica KPI / report
# --------------------------------------------------------------------------- #
def safe_div(a, b):
    return (a / b) if b else 0.0


def aggregate(rows):
    """Somma le metriche di una lista di rilevazioni e calcola i tassi."""
    tot = {m: 0 for m in METRICS}
    for r in rows:
        for m in METRICS:
            tot[m] += r[m]
    kpi = {
        "days": len(rows),
        **tot,
        "set_rate": safe_div(tot["appointments_set"], tot["conversations"]),     # conv -> set
        "show_rate": safe_div(tot["appointments_shown"], tot["appointments_set"]),# set -> show
        "close_rate": safe_div(tot["sales"], tot["appointments_shown"]),          # show -> vendita
        "contact_to_set": safe_div(tot["appointments_set"], tot["contacts"]),
        "activity": tot["contacts"] + tot["conversations"] + tot["followups"],
        "rev_per_hour": safe_div(tot["revenue"], tot["hours"]),
        "rev_per_sale": safe_div(tot["revenue"], tot["sales"]),
        "appts_per_hour": safe_div(tot["appointments_set"], tot["hours"]),
        "sales_per_day": safe_div(tot["sales"], len(rows)),
    }
    return kpi


def effort_score(kpi):
    """Indice di impegno 0-100: volume di attività normalizzato per giorno lavorato."""
    days = max(kpi["days"], 1)
    activity_day = kpi["activity"] / days
    hours_day = kpi["hours"] / days
    # Riferimenti indicativi: ~80 attività/giorno e ~7 ore/giorno = 100.
    score = (min(activity_day / 80.0, 1.2) * 0.7 + min(hours_day / 7.0, 1.2) * 0.3) * 100
    return round(min(score, 120), 1)


def results_score(kpi):
    """Indice di risultati 0-100: qualità della conversione lungo il funnel."""
    # Riferimenti: set 25%, show 75%, close 30%.
    s = (
        min(safe_div(kpi["set_rate"], 0.25), 1.3) * 0.35
        + min(safe_div(kpi["show_rate"], 0.75), 1.3) * 0.25
        + min(safe_div(kpi["close_rate"], 0.30), 1.3) * 0.40
    ) * 100
    return round(min(s, 130), 1)


def build_report(conn, setter_id, dfrom, dto):
    rows = conn.execute(
        "SELECT * FROM entries WHERE setter_id=? AND date>=? AND date<=? ORDER BY date",
        (setter_id, dfrom, dto),
    ).fetchall()
    rows = [dict(r) for r in rows]

    kpi = aggregate(rows)
    kpi["effort_score"] = effort_score(kpi)
    kpi["results_score"] = results_score(kpi)

    # Confronto andamento: divide il periodo a metà (prima vs seconda parte).
    mid = len(rows) // 2
    first, second = rows[:mid], rows[mid:]
    trend = {}
    if first and second:
        ka, kb = aggregate(first), aggregate(second)
        ka["effort_score"], ka["results_score"] = effort_score(ka), results_score(ka)
        kb["effort_score"], kb["results_score"] = effort_score(kb), results_score(kb)
        for key in ["effort_score", "results_score", "activity", "appointments_set",
                    "sales", "revenue", "set_rate", "show_rate", "close_rate", "rev_per_hour"]:
            a, b = ka.get(key, 0), kb.get(key, 0)
            trend[key] = {"prev": a, "curr": b, "delta_pct": round(safe_div(b - a, a) * 100, 1) if a else None}

    # Serie temporale settimanale per i grafici.
    weekly = {}
    for r in rows:
        d = dt.date.fromisoformat(r["date"])
        wk = (d - dt.timedelta(days=d.weekday())).isoformat()  # lunedì della settimana
        w = weekly.setdefault(wk, {m: 0 for m in METRICS})
        for m in METRICS:
            w[m] += r[m]
    series = []
    for wk in sorted(weekly):
        wkpi = aggregate([_as_row(weekly[wk])])
        series.append({
            "week": wk,
            "activity": weekly[wk]["contacts"] + weekly[wk]["conversations"] + weekly[wk]["followups"],
            "hours": round(weekly[wk]["hours"], 1),
            "appointments_set": weekly[wk]["appointments_set"],
            "sales": weekly[wk]["sales"],
            "revenue": round(weekly[wk]["revenue"], 2),
            "effort_score": effort_score(aggregate([_as_row(weekly[wk])])),
            "results_score": results_score(wkpi),
        })

    return {"kpi": kpi, "trend": trend, "series": series, "entries": rows}


def _as_row(d):
    # I report aggregano dict che hanno solo METRICS; aggregate legge per chiave.
    return d


def verdict(trend):
    """Genera un giudizio testuale su impegno e risultati."""
    def label(delta):
        if delta is None:
            return "stabile"
        if delta > 8:
            return "in crescita"
        if delta < -8:
            return "in calo"
        return "stabile"
    if not trend:
        return {"effort": "n/d", "results": "n/d", "summary": "Servono almeno alcuni giorni di dati per valutare l'andamento."}
    e = label(trend.get("effort_score", {}).get("delta_pct"))
    r = label(trend.get("results_score", {}).get("delta_pct"))
    msg = {
        ("in crescita", "in crescita"): "Ottimo: sta aumentando l'impegno e migliorando i risultati.",
        ("in crescita", "stabile"): "Sta lavorando di più ma i risultati non crescono allo stesso ritmo: lavorare sulla qualità della conversione.",
        ("in crescita", "in calo"): "Più attività ma risultati in calo: probabile problema di qualità/targeting, non di impegno.",
        ("stabile", "in crescita"): "Stessa attività, risultati in miglioramento: sta diventando più efficiente.",
        ("stabile", "stabile"): "Performance stabile su impegno e risultati.",
        ("stabile", "in calo"): "Impegno costante ma risultati in calo: verificare qualità lead e processo di set.",
        ("in calo", "in crescita"): "Lavora meno ma rende di più: molto efficiente, ma attenzione al volume.",
        ("in calo", "stabile"): "Impegno in calo con risultati per ora stabili: rischio cali futuri, monitorare.",
        ("in calo", "in calo"): "Attenzione: calano sia impegno sia risultati. Intervento consigliato.",
    }.get((e, r), "")
    return {"effort": e, "results": r, "summary": msg}


# --------------------------------------------------------------------------- #
# HTTP handler
# --------------------------------------------------------------------------- #
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # silenzia il logging di default

    # -- utility --------------------------------------------------------------
    def _send_json(self, data, status=200):
        body = json.dumps(data, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, text, content_type="text/plain; charset=utf-8", status=200, filename=None):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body_json(self):
        length = int(self.headers.get("Content-Length", 0))
        if not length:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def _static(self, path):
        if path == "/" or path == "":
            path = "/index.html"
        fp = os.path.normpath(os.path.join(STATIC_DIR, path.lstrip("/")))
        if not fp.startswith(STATIC_DIR) or not os.path.isfile(fp):
            self._send_text("Not found", status=404)
            return
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".json": "application/json; charset=utf-8",
        }.get(os.path.splitext(fp)[1], "application/octet-stream")
        with open(fp, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # -- routing --------------------------------------------------------------
    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path == "/api/setters":
                return self.api_list_setters()
            if u.path == "/api/entries":
                return self.api_list_entries(q)
            if u.path == "/api/report":
                return self.api_report(q)
            if u.path == "/api/overview":
                return self.api_overview(q)
            if u.path == "/api/export":
                return self.api_export(q)
            return self._static(u.path)
        except Exception as e:
            self._send_json({"error": str(e)}, status=500)

    def do_POST(self):
        u = urlparse(self.path)
        try:
            if u.path == "/api/setters":
                return self.api_create_setter()
            if u.path == "/api/entries":
                return self.api_upsert_entry()
            if u.path == "/api/import":
                return self.api_import()
            self._send_json({"error": "not found"}, status=404)
        except Exception as e:
            self._send_json({"error": str(e)}, status=500)

    def do_PATCH(self):
        u = urlparse(self.path)
        try:
            parts = u.path.strip("/").split("/")
            if len(parts) == 3 and parts[0] == "api" and parts[1] == "setters":
                return self.api_update_setter(int(parts[2]))
            self._send_json({"error": "not found"}, status=404)
        except Exception as e:
            self._send_json({"error": str(e)}, status=500)

    def do_DELETE(self):
        u = urlparse(self.path)
        try:
            parts = u.path.strip("/").split("/")
            if len(parts) == 3 and parts[0] == "api" and parts[1] == "setters":
                return self.api_delete_setter(int(parts[2]))
            if len(parts) == 3 and parts[0] == "api" and parts[1] == "entries":
                return self.api_delete_entry(int(parts[2]))
            self._send_json({"error": "not found"}, status=404)
        except Exception as e:
            self._send_json({"error": str(e)}, status=500)

    # -- endpoints setters ----------------------------------------------------
    def api_list_setters(self):
        conn = get_db()
        rows = conn.execute("SELECT * FROM setters ORDER BY active DESC, name").fetchall()
        conn.close()
        self._send_json([dict(r) for r in rows])

    def api_create_setter(self):
        data = self._body_json()
        name = (data.get("name") or "").strip()
        if not name:
            return self._send_json({"error": "Nome obbligatorio"}, status=400)
        conn = get_db()
        cur = conn.execute(
            "INSERT INTO setters(name, active, created_at) VALUES (?,1,?)",
            (name, dt.datetime.now().isoformat()),
        )
        conn.commit()
        sid = cur.lastrowid
        row = conn.execute("SELECT * FROM setters WHERE id=?", (sid,)).fetchone()
        conn.close()
        self._send_json(dict(row), status=201)

    def api_update_setter(self, sid):
        data = self._body_json()
        conn = get_db()
        fields, vals = [], []
        if "name" in data:
            fields.append("name=?"); vals.append(data["name"].strip())
        if "active" in data:
            fields.append("active=?"); vals.append(1 if data["active"] else 0)
        if fields:
            vals.append(sid)
            conn.execute(f"UPDATE setters SET {','.join(fields)} WHERE id=?", vals)
            conn.commit()
        row = conn.execute("SELECT * FROM setters WHERE id=?", (sid,)).fetchone()
        conn.close()
        self._send_json(dict(row) if row else {})

    def api_delete_setter(self, sid):
        conn = get_db()
        conn.execute("DELETE FROM setters WHERE id=?", (sid,))
        conn.commit()
        conn.close()
        self._send_json({"ok": True})

    # -- endpoints entries ----------------------------------------------------
    def api_list_entries(self, q):
        sid = q.get("setter_id", [None])[0]
        conn = get_db()
        if sid:
            rows = conn.execute(
                "SELECT * FROM entries WHERE setter_id=? ORDER BY date DESC LIMIT 400", (sid,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM entries ORDER BY date DESC LIMIT 400").fetchall()
        conn.close()
        self._send_json([dict(r) for r in rows])

    def api_upsert_entry(self):
        data = self._body_json()
        sid = data.get("setter_id")
        date = (data.get("date") or "").strip()
        if not sid or not date:
            return self._send_json({"error": "setter_id e date obbligatori"}, status=400)
        vals = [self._num(data.get(m)) for m in METRICS]
        notes = (data.get("notes") or "").strip()
        conn = get_db()
        conn.execute(
            f"""INSERT INTO entries(setter_id,date,{','.join(METRICS)},notes)
                VALUES (?,?,{','.join(['?']*len(METRICS))},?)
                ON CONFLICT(setter_id,date) DO UPDATE SET
                {','.join(f'{m}=excluded.{m}' for m in METRICS)}, notes=excluded.notes""",
            [sid, date] + vals + [notes],
        )
        conn.commit()
        conn.close()
        self._send_json({"ok": True}, status=201)

    def api_delete_entry(self, eid):
        conn = get_db()
        conn.execute("DELETE FROM entries WHERE id=?", (eid,))
        conn.commit()
        conn.close()
        self._send_json({"ok": True})

    @staticmethod
    def _num(v):
        if v in (None, ""):
            return 0
        try:
            return float(v)
        except (TypeError, ValueError):
            return 0

    # -- import / export CSV --------------------------------------------------
    def api_import(self):
        data = self._body_json()
        sid = data.get("setter_id")
        text = data.get("csv") or ""
        if not sid or not text.strip():
            return self._send_json({"error": "setter_id e csv obbligatori"}, status=400)
        # Rileva delimitatore , o ;
        delim = ";" if text.count(";") > text.count(",") else ","
        reader = csv.DictReader(io.StringIO(text), delimiter=delim)
        # Normalizza intestazioni
        alias = {
            "data": "date", "giorno": "date", "date": "date",
            "ore": "hours", "hours": "hours",
            "contatti": "contacts", "contacts": "contacts", "dm": "contacts", "chiamate": "contacts",
            "conversazioni": "conversations", "conversations": "conversations",
            "followup": "followups", "follow-up": "followups", "follow up": "followups", "followups": "followups",
            "appuntamenti": "appointments_set", "set": "appointments_set", "appointments_set": "appointments_set", "fissati": "appointments_set",
            "show": "appointments_shown", "presentati": "appointments_shown", "appointments_shown": "appointments_shown",
            "vendite": "sales", "sales": "sales", "chiuse": "sales",
            "fatturato": "revenue", "revenue": "revenue", "incasso": "revenue",
            "note": "notes", "notes": "notes",
        }
        conn = get_db()
        imported, errors = 0, []
        for i, raw in enumerate(reader, start=2):
            rec = {}
            for k, v in raw.items():
                if k is None:
                    continue
                key = alias.get(k.strip().lower())
                if key:
                    rec[key] = v
            date = (rec.get("date") or "").strip()
            if not date:
                errors.append(f"riga {i}: data mancante")
                continue
            date = self._parse_date(date)
            if not date:
                errors.append(f"riga {i}: data non valida")
                continue
            vals = [self._num(str(rec.get(m, "")).replace(",", ".") if m == "revenue" or m == "hours" else rec.get(m)) for m in METRICS]
            notes = (rec.get("notes") or "").strip()
            conn.execute(
                f"""INSERT INTO entries(setter_id,date,{','.join(METRICS)},notes)
                    VALUES (?,?,{','.join(['?']*len(METRICS))},?)
                    ON CONFLICT(setter_id,date) DO UPDATE SET
                    {','.join(f'{m}=excluded.{m}' for m in METRICS)}, notes=excluded.notes""",
                [sid, date] + vals + [notes],
            )
            imported += 1
        conn.commit()
        conn.close()
        self._send_json({"imported": imported, "errors": errors})

    @staticmethod
    def _parse_date(s):
        s = s.strip()
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%m/%d/%Y"):
            try:
                return dt.datetime.strptime(s, fmt).date().isoformat()
            except ValueError:
                continue
        return None

    def api_export(self, q):
        sid = q.get("setter_id", [None])[0]
        conn = get_db()
        if sid:
            rows = conn.execute("SELECT * FROM entries WHERE setter_id=? ORDER BY date", (sid,)).fetchall()
            sname = conn.execute("SELECT name FROM setters WHERE id=?", (sid,)).fetchone()
            fname = f"export_{(sname['name'] if sname else 'setter').replace(' ','_')}.csv"
        else:
            rows = conn.execute("SELECT * FROM entries ORDER BY setter_id, date").fetchall()
            fname = "export_tutti.csv"
        conn.close()
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["date"] + METRICS + ["notes"])
        for r in rows:
            w.writerow([r["date"]] + [r[m] for m in METRICS] + [r["notes"]])
        self._send_text(out.getvalue(), content_type="text/csv; charset=utf-8", filename=fname)

    # -- report ---------------------------------------------------------------
    def api_report(self, q):
        sid = q.get("setter_id", [None])[0]
        dfrom = q.get("from", [None])[0]
        dto = q.get("to", [None])[0]
        if not sid:
            return self._send_json({"error": "setter_id obbligatorio"}, status=400)
        if not dfrom or not dto:
            dto = dt.date.today().isoformat()
            dfrom = (dt.date.today() - dt.timedelta(days=56)).isoformat()
        conn = get_db()
        rep = build_report(conn, sid, dfrom, dto)
        setter = conn.execute("SELECT * FROM setters WHERE id=?", (sid,)).fetchone()
        conn.close()
        rep["verdict"] = verdict(rep["trend"])
        rep["setter"] = dict(setter) if setter else None
        rep["range"] = {"from": dfrom, "to": dto}
        self._send_json(rep)

    def api_overview(self, q):
        dfrom = q.get("from", [None])[0]
        dto = q.get("to", [None])[0]
        if not dfrom or not dto:
            dto = dt.date.today().isoformat()
            dfrom = (dt.date.today() - dt.timedelta(days=56)).isoformat()
        conn = get_db()
        setters = conn.execute("SELECT * FROM setters WHERE active=1 ORDER BY name").fetchall()
        result = []
        for s in setters:
            rows = conn.execute(
                "SELECT * FROM entries WHERE setter_id=? AND date>=? AND date<=?",
                (s["id"], dfrom, dto),
            ).fetchall()
            rows = [dict(r) for r in rows]
            kpi = aggregate(rows)
            kpi["effort_score"] = effort_score(kpi)
            kpi["results_score"] = results_score(kpi)
            result.append({"id": s["id"], "name": s["name"], "kpi": kpi})
        conn.close()
        result.sort(key=lambda x: x["kpi"]["results_score"], reverse=True)
        self._send_json({"setters": result, "range": {"from": dfrom, "to": dto}})


def main():
    init_db()
    os.makedirs(STATIC_DIR, exist_ok=True)
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"Setter Tracker attivo su http://localhost:{PORT}")
    print(f"Database: {db.backend_name()}")
    print("Premi Ctrl+C per fermare.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
