"""Persistence for the RAW layer. Monthly loads are CUMULATIVE and append-only:
 - a new key is added; a re-uploaded key overwrites the *current* value; unchanged rows are left alone
 - nothing is ever deleted: every superseded value stays in the ledger and is retrievable via row_history()
Portable SQL: SQLite for dev/tests, PostgreSQL via psycopg (DATA_URL=postgresql://...)."""
import hashlib
import json
import sqlite3
import threading
from datetime import date, datetime, timezone

from .schemas import SCHEMAS, key_cols

RISK_TYPES = ("Geography / country concentration", "Geopolitical exposure", "Sanctions / public restriction", "Adverse news", "Supply disruption",
              "Financial / operational signal", "Natural disaster exposure", "Supplier dependency")
PK = {"sqlite": "INTEGER PRIMARY KEY AUTOINCREMENT", "postgres": "BIGSERIAL PRIMARY KEY"}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(url):
    if url.startswith("postgres"):
        import psycopg  # optional dependency, needed only for PostgreSQL
        return psycopg.connect(url), "postgres"
    return sqlite3.connect(url.replace("sqlite:///", "").replace("sqlite://", "") or ":memory:", check_same_thread=False), "sqlite"


def dkey(ds, row):
    parts = [row[c].strip().upper() for c in key_cols(ds)]
    return "|".join(parts) if all(parts) else None


class Repo:
    def __init__(self, url=":memory:", schema=None):
        self.conn, self.d = connect(url)
        self.lock = threading.RLock()
        self.schema = schema
        if schema and self.d == "postgres":  # one PostgreSQL schema per organisation: tables are never shared
            assert schema.isalnum(), "unsafe schema name"
            self._x(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
            self._x(f'SET search_path TO "{schema}"')
        pk = PK[self.d]
        for ddl in (
            f"CREATE TABLE IF NOT EXISTS dataset_version(id {pk}, dataset TEXT NOT NULL, version INTEGER NOT NULL, filename TEXT, sha256 TEXT,"
            " period TEXT, status TEXT NOT NULL, row_count INTEGER NOT NULL DEFAULT 0, stats TEXT, is_demo INTEGER NOT NULL DEFAULT 0,"
            " uploaded_by TEXT, uploaded_at TEXT, issues TEXT, UNIQUE(dataset, version))",
            "CREATE TABLE IF NOT EXISTS raw_row(version_id BIGINT NOT NULL REFERENCES dataset_version(id), row_no INTEGER NOT NULL,"
            " dkey TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(version_id, row_no))",
            "CREATE INDEX IF NOT EXISTS raw_row_key ON raw_row(dkey)",
            "CREATE TABLE IF NOT EXISTS current_row(dataset TEXT NOT NULL, dkey TEXT NOT NULL, version_id BIGINT NOT NULL, row_no INTEGER NOT NULL,"
            " PRIMARY KEY(dataset, dkey))",
            f"CREATE TABLE IF NOT EXISTS match_decision(id {pk}, member_key TEXT NOT NULL, anchor TEXT, decision TEXT NOT NULL, note TEXT, actor TEXT, ts TEXT)",
            f"CREATE TABLE IF NOT EXISTS risk_signal(id {pk}, supplier_id TEXT NOT NULL, signal_type TEXT, source TEXT, published TEXT, evidence TEXT, impact TEXT,"
            " interpretation TEXT, due_diligence TEXT, status TEXT NOT NULL DEFAULT 'open', actor TEXT, ts TEXT)",
            f"CREATE TABLE IF NOT EXISTS class_run(id {pk}, ts TEXT, trigger_kind TEXT, model TEXT, actor TEXT, lines INTEGER, new_lines INTEGER, reused INTEGER, changed INTEGER, overlap INTEGER, unchanged INTEGER, stability REAL)",
            f"CREATE TABLE IF NOT EXISTS class_result(id {pk}, rkey TEXT NOT NULL, input_hash TEXT, run_id BIGINT, data TEXT, ts TEXT)",
            "CREATE TABLE IF NOT EXISTS class_current(rkey TEXT PRIMARY KEY, result_id BIGINT NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS review_item(id {pk}, kind TEXT NOT NULL, opco TEXT, l1 TEXT, item_key TEXT, batch TEXT, status TEXT NOT NULL, lines INTEGER, spend REAL, flagged INTEGER,"
            " created_ts TEXT, decided_by TEXT, decided_ts TEXT, note TEXT, from_l1 TEXT)",
            "CREATE TABLE IF NOT EXISTS review_line(rkey TEXT PRIMARY KEY, item_id BIGINT NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS notification(id {pk}, ts TEXT, recipient TEXT NOT NULL, title TEXT, body TEXT, kind TEXT, item_id BIGINT, is_read INTEGER NOT NULL DEFAULT 0)",
            f"CREATE TABLE IF NOT EXISTS audit_event(id {pk}, ts TEXT, actor TEXT, action TEXT, entity TEXT, detail TEXT)",
            "CREATE TABLE IF NOT EXISTS translation(h TEXT PRIMARY KEY, lang TEXT, src TEXT, en TEXT, source TEXT, conf REAL, ts TEXT)",
            "CREATE TABLE IF NOT EXISTS setting(k TEXT PRIMARY KEY, v TEXT)"):
            self._x(ddl)
        self.conn.commit()

    def _x(self, sql, p=(), many=False):
        cur = self.conn.cursor()
        (cur.executemany if many else cur.execute)(sql if self.d == "sqlite" else sql.replace("?", "%s"), p)
        return cur

    def _insert(self, sql, p):
        return self._x(sql + " RETURNING id", p).fetchone()[0] if self.d == "postgres" else self._x(sql, p).lastrowid

    def close(self):
        with self.lock:
            self.conn.close()

    def drop_schema(self):
        with self.lock:
            if self.d == "postgres" and self.schema:
                self._x(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE')
                self.conn.commit()

    def audit(self, actor, action, entity, detail=None):
        self._x("INSERT INTO audit_event(ts,actor,action,entity,detail) VALUES(?,?,?,?,?)", (_now(), actor, action, entity, json.dumps(detail, default=str)))

    def save_upload(self, result, data: bytes, actor, period=None, is_demo=False, allow_replace=False):
        ds, ok = result["dataset"], result["status"] == "validated"
        sha, period = hashlib.sha256(data).hexdigest(), period or _now()[:7]
        with self.lock:
            if ok and self._x("SELECT 1 FROM dataset_version WHERE dataset=? AND sha256=? AND status='validated'", (ds, sha)).fetchone():
                return {"status": "duplicate", "detail": "this exact file was already loaded; nothing changed"}
            if ds == "taxonomy" and ok and not allow_replace and self._x("SELECT 1 FROM current_row WHERE dataset='taxonomy' LIMIT 1").fetchone():
                self.audit(actor, "taxonomy_change_blocked", ds, {"file": result["filename"]})
                self.conn.commit()
                return {"status": "locked", "detail": "The Ooredoo taxonomy is loaded once and is locked. Only an Administrator can replace it, deliberately."}
            ver = self._x("SELECT COALESCE(MAX(version),0)+1 FROM dataset_version WHERE dataset=?", (ds,)).fetchone()[0]
            stats = {"added": 0, "overwritten": 0, "unchanged": 0, "skipped_blank_key": 0}
            new = {}
            if ok:
                for r in result["rows"]:
                    k = dkey(ds, r)
                    if k is None:
                        stats["skipped_blank_key"] += 1
                    else:  # a repeated key inside one file: the later row wins
                        new[k] = (r["_row"], json.dumps({c: v for c, v in r.items() if c != "_row"}, ensure_ascii=False))
                old = dict(self._x("SELECT c.dkey, r.data FROM current_row c JOIN raw_row r ON r.version_id=c.version_id AND r.row_no=c.row_no WHERE c.dataset=?", (ds,)).fetchall())
                for k, (_, d) in new.items():
                    stats["added" if k not in old else "unchanged" if old[k] == d else "overwritten"] += 1
            vid = self._insert(
                "INSERT INTO dataset_version(dataset,version,filename,sha256,period,status,row_count,stats,is_demo,uploaded_by,uploaded_at,issues) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (ds, ver, result["filename"], sha, period, result["status"], len(result["rows"]) if ok else 0, json.dumps(stats), int(is_demo), actor, _now(), json.dumps(result["issues"])))
            if ok:
                chg = [(k, rn, d) for k, (rn, d) in new.items() if k not in old or old[k] != d]
                self._x("INSERT INTO raw_row(version_id,row_no,dkey,data) VALUES(?,?,?,?)", [(vid, rn, k, d) for k, rn, d in chg], many=True)
                self._x("INSERT INTO current_row(dataset,dkey,version_id,row_no) VALUES(?,?,?,?) ON CONFLICT(dataset,dkey) DO UPDATE SET version_id=excluded.version_id,row_no=excluded.row_no",
                        [(ds, k, vid, rn) for k, rn, d in chg], many=True)
            self.audit(actor, "upload", ds, {"version": ver, "period": period, "status": result["status"], "file": result["filename"], **stats})
            self.conn.commit()
        return {"status": result["status"], "version": ver, "period": period, "stats": stats, "issues": result["issues"]}

    def rows(self, ds):
        """Current value of every key, exactly as uploaded."""
        with self.lock:
            cur = self._x("SELECT r.row_no, r.data FROM current_row c JOIN raw_row r ON r.version_id=c.version_id AND r.row_no=c.row_no"
                          " WHERE c.dataset=? ORDER BY c.dkey", (ds,))
            return [{"_row": n, **json.loads(d)} for n, d in cur.fetchall()]

    def row_history(self, ds, key):
        with self.lock:
            cur = self._x("SELECT v.version, v.period, v.uploaded_at, r.data FROM raw_row r JOIN dataset_version v ON v.id=r.version_id"
                          " WHERE v.dataset=? AND r.dkey=? ORDER BY v.version", (ds, key.strip().upper()))
            return [{"version": a, "period": b, "uploaded_at": c, "data": json.loads(d)} for a, b, c, d in cur.fetchall()]

    def versions(self, ds=None):
        with self.lock:
            cur = self._x("SELECT id,dataset,version,filename,period,status,row_count,stats,is_demo,uploaded_by,uploaded_at FROM dataset_version"
                          + (" WHERE dataset=?" if ds else "") + " ORDER BY dataset, version DESC", (ds,) if ds else ())
            cols = [c[0] for c in cur.description]
            return [{**dict(zip(cols, r)), "stats": json.loads(r[7] or "{}")} for r in cur.fetchall()]

    def by_opco(self):
        """Row counts per OpCo for the OpCo-owned tables (keys start with the OpCo code)."""
        e = "substr(dkey,1,instr(dkey,'|')-1)" if self.d == "sqlite" else "split_part(dkey,'|',1)"
        with self.lock:
            rows = self._x(f"SELECT dataset, {e}, COUNT(*) FROM current_row GROUP BY dataset, {e}").fetchall()
        out = {}
        for ds, o, n in rows:
            if ds in SCHEMAS and "opco_code" in SCHEMAS[ds].cols and ds != "opco":
                out.setdefault(ds, {})[o] = n
        return out

    def status(self):
        with self.lock:
            cnt = dict(self._x("SELECT dataset, COUNT(*) FROM current_row GROUP BY dataset").fetchall())
            per = self._x("SELECT dataset, period, COUNT(*) FROM dataset_version WHERE status='validated' GROUP BY dataset, period ORDER BY period").fetchall()
        return [{"dataset": n, "label": s.label, "current_rows": cnt.get(n, 0), "periods": [p for d, p, _ in per if d == n]} for n, s in SCHEMAS.items()]

    def add_risk(self, r, actor):
        """A risk signal needs a cited source, a publication date and evidence. Risk is never inferred from country or spend alone."""
        miss = [k for k in ("supplier_id", "signal_type", "source", "published", "evidence", "impact", "due_diligence") if not (r.get(k) or "").strip()]
        if miss:
            raise ValueError("Missing: " + ", ".join(miss))
        if r["signal_type"] not in RISK_TYPES:
            raise ValueError("Unknown signal type")
        if r["impact"] not in ("Low", "Medium", "High"):
            raise ValueError("Impact must be Low, Medium or High")
        try:
            date.fromisoformat(r["published"].strip())
        except ValueError:
            raise ValueError("published must be a date (YYYY-MM-DD)")
        with self.lock:
            rid = self._insert("INSERT INTO risk_signal(supplier_id,signal_type,source,published,evidence,impact,interpretation,due_diligence,actor,ts) VALUES(?,?,?,?,?,?,?,?,?,?)",
                               (r["supplier_id"].strip().upper(), r["signal_type"], r["source"].strip(), r["published"].strip(), r["evidence"].strip(), r["impact"],
                                (r.get("interpretation") or "").strip() or "Analyst-entered; no AI interpretation", r["due_diligence"].strip(), actor, _now()))
            self.audit(actor, "risk_signal_added", r["supplier_id"], {"id": rid, "type": r["signal_type"], "source": r["source"]})
            self.conn.commit()
        return rid

    def close_risk(self, rid, actor):
        """Signals are closed, never deleted."""
        with self.lock:
            n = self._x("UPDATE risk_signal SET status='closed' WHERE id=?", (rid,)).rowcount
            self.audit(actor, "risk_signal_closed", str(rid))
            self.conn.commit()
        return n > 0

    def risks(self, status="open"):
        with self.lock:
            cur = self._x("SELECT id,supplier_id,signal_type,source,published,evidence,impact,interpretation,due_diligence,status,actor,ts FROM risk_signal WHERE status=? ORDER BY published DESC", (status,))
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def class_frozen(self):
        """Current stored classification per line (append-only ledger; the latest entry per line is current)."""
        with self.lock:
            cur = self._x("SELECT c.rkey, r.input_hash, r.data FROM class_current c JOIN class_result r ON r.id=c.result_id").fetchall()
        return {k: {"hash": h, "data": json.loads(d)} for k, h, d in cur}

    def class_store(self, stats, fresh, trigger, actor, model):
        """Records a run and the lines classified in it. Nothing is overwritten or deleted."""
        if not fresh and trigger != "reclassify":
            return None
        with self.lock:
            rid = self._insert("INSERT INTO class_run(ts,trigger_kind,model,actor,lines,new_lines,reused,changed,overlap,unchanged,stability) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                               (_now(), trigger, model, actor, stats["lines"], stats["new_lines"], stats["reused"], stats["changed"], stats["overlap"], stats["unchanged"], stats["stability"]))
            for k, r in fresh:
                data = {a: b for a, b in r.items() if a not in ("key", "fresh", "hash", "opco")}
                rr = self._insert("INSERT INTO class_result(rkey,input_hash,run_id,data,ts) VALUES(?,?,?,?,?)", (k, r["hash"], rid, json.dumps(data), _now()))
                self._x("INSERT INTO class_current(rkey,result_id) VALUES(?,?) ON CONFLICT(rkey) DO UPDATE SET result_id=excluded.result_id", (k, rr))
            self.audit(actor, "classification_run", trigger, {"run": rid, **stats})
            self.conn.commit()
        return rid

    def class_runs(self, limit=20):
        with self.lock:
            cur = self._x("SELECT id,ts,trigger_kind,model,actor,lines,new_lines,reused,changed,overlap,unchanged,stability FROM class_run ORDER BY id DESC LIMIT ?", (limit,))
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    # ---- review layer: AI enrichment is proposed in the load layer and reaches the reporting layer only once a category manager accepts it
    def rv_add(self, kind, opco, l1, item_key, batch, lines, spend, flagged, rkeys=(), from_l1="", note=""):
        with self.lock:
            iid = self._insert("INSERT INTO review_item(kind,opco,l1,item_key,batch,status,lines,spend,flagged,created_ts,from_l1,note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                               (kind, opco, l1, item_key, str(batch), "pending", lines, spend, flagged, _now(), from_l1, note))
            if rkeys:
                self._x("INSERT INTO review_line(rkey,item_id) VALUES(?,?) ON CONFLICT(rkey) DO UPDATE SET item_id=excluded.item_id", [(k, iid) for k in rkeys], many=True)
            self.conn.commit()
        return iid

    def rv_items(self, status=None, kind=None, opco_in=None):
        q, p = "SELECT id,kind,opco,l1,item_key,batch,status,lines,spend,flagged,created_ts,decided_by,decided_ts,note,from_l1 FROM review_item WHERE 1=1", []
        if status:
            q += " AND status=?"
            p.append(status)
        if kind:
            q += " AND kind=?"
            p.append(kind)
        with self.lock:
            cur = self._x(q + " ORDER BY id DESC", tuple(p))
            cols = [c[0] for c in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        return [r for r in rows if opco_in is None or r["opco"] in opco_in]

    def rv_get(self, iid):
        r = [x for x in self.rv_items() if x["id"] == iid]
        return r[0] if r else None

    def rv_lines(self, iid):
        with self.lock:
            return [r[0] for r in self._x("SELECT rkey FROM review_line WHERE item_id=? ORDER BY rkey", (iid,)).fetchall()]

    def rv_decide(self, iid, status, actor, note=""):
        with self.lock:
            self._x("UPDATE review_item SET status=?, decided_by=?, decided_ts=?, note=? WHERE id=?", (status, actor, _now(), note, iid))
            self.audit(actor, "review_" + status, "review_item", {"id": iid, "note": note})
            self.conn.commit()

    def rv_known_lines(self):
        with self.lock:
            return {r[0] for r in self._x("SELECT rkey FROM review_line").fetchall()}

    def rv_status_map(self):
        with self.lock:
            return dict(self._x("SELECT l.rkey, i.status FROM review_line l JOIN review_item i ON i.id=l.item_id").fetchall())

    def rv_key_status(self):
        with self.lock:
            return dict(self._x("SELECT item_key, status FROM review_item WHERE item_key IS NOT NULL AND item_key<>'' ORDER BY id").fetchall())

    def notify_add(self, recipient, title, body, kind="", item_id=None):
        with self.lock:
            self._x("INSERT INTO notification(ts,recipient,title,body,kind,item_id) VALUES(?,?,?,?,?,?)", (_now(), recipient, title, body, kind, item_id))
            self.conn.commit()

    def notifications(self, recipient, limit=50):
        with self.lock:
            cur = self._x("SELECT id,ts,title,body,kind,item_id,is_read FROM notification WHERE recipient=? ORDER BY id DESC LIMIT ?", (recipient, limit))
            cols = [c[0] for c in cur.description]
            return [{**dict(zip(cols, r)), "read": bool(r[6])} for r in cur.fetchall()]

    def notify_read(self, recipient, ids=None):
        with self.lock:
            if ids:
                self._x("UPDATE notification SET is_read=1 WHERE recipient=? AND id IN (" + ",".join("?" * len(ids)) + ")", (recipient, *ids))
            else:
                self._x("UPDATE notification SET is_read=1 WHERE recipient=?", (recipient,))
            self.conn.commit()

    def signature(self):
        with self.lock:
            return (self._x("SELECT COALESCE(MAX(id),0) FROM dataset_version").fetchone()[0], self._x("SELECT COALESCE(MAX(id),0) FROM match_decision").fetchone()[0],
                    self._x("SELECT COALESCE(MAX(id),0) FROM class_run").fetchone()[0], *self._x("SELECT COUNT(*), COALESCE(MAX(id),0), COALESCE(MAX(decided_ts),'') FROM review_item").fetchone())

    def decide(self, member_key, anchor, decision, actor, note=""):
        """Review decisions are an append-only ledger; the latest decision per record wins and 'Reopen' clears it."""
        with self.lock:
            self._x("INSERT INTO match_decision(member_key,anchor,decision,note,actor,ts) VALUES(?,?,?,?,?,?)", (member_key, anchor, decision, note, actor, _now()))
            self.audit(actor, "match_" + decision.lower(), "harmonization", {"member": member_key, "anchor": anchor, "note": note})
            self.conn.commit()

    def decisions(self):
        with self.lock:
            cur = self._x("SELECT member_key,anchor,decision,note,actor,ts FROM match_decision ORDER BY id").fetchall()
        d = {r[0]: dict(zip(("member_key", "anchor", "decision", "note", "actor", "ts"), r)) for r in cur}
        return {k: v for k, v in d.items() if v["decision"] != "Reopen"}

    # ---- translations of French and Arabic text (stored when a language model produced them) and per-organisation settings
    def tr_get(self, texts):
        """{text: (english, confidence, source)} for the texts that have a stored translation."""
        by = {hashlib.sha256(t.encode()).hexdigest(): t for t in texts}
        out, hs = {}, list(by)
        with self.lock:
            for i in range(0, len(hs), 400):
                ch = hs[i:i + 400]
                for h, en, conf, src in self._x("SELECT h,en,conf,source FROM translation WHERE h IN (" + ",".join("?" * len(ch)) + ")", ch).fetchall():
                    out[by[h]] = (en, conf, src)
        return out

    def tr_put(self, items):
        """items: (text, language, english, source, confidence). A stored translation is replaced when the same text is translated again."""
        with self.lock:
            for t, lang, en, src, conf in items:
                h = hashlib.sha256(t.encode()).hexdigest()
                self._x("DELETE FROM translation WHERE h=?", (h,))
                self._x("INSERT INTO translation(h,lang,src,en,source,conf,ts) VALUES(?,?,?,?,?,?,?)", (h, lang, t, en, src, conf, _now()))
            self.conn.commit()

    def tr_clear(self):
        with self.lock:
            self._x("DELETE FROM translation")
            self.conn.commit()

    def tr_count(self):
        with self.lock:
            return self._x("SELECT COUNT(*) FROM translation").fetchone()[0]

    def get_setting(self, k, default=None):
        with self.lock:
            r = self._x("SELECT v FROM setting WHERE k=?", (k,)).fetchone()
        return r[0] if r else default

    def set_setting(self, k, v, actor=""):
        with self.lock:
            self._x("DELETE FROM setting WHERE k=?", (k,))
            self._x("INSERT INTO setting(k,v) VALUES(?,?)", (k, str(v)))
            self.conn.commit()
        self.audit(actor, "setting", k, {"value": str(v)})

    def audit_events(self, limit=100):
        with self.lock:
            cur = self._x("SELECT ts,actor,action,entity,detail FROM audit_event ORDER BY id DESC LIMIT ?", (limit,))
            return [dict(zip(("ts", "actor", "action", "entity", "detail"), r)) for r in cur.fetchall()]
