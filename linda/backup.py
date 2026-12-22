"""Daily backups of everything Linda keeps: the SQLite database (finance, clients, tasks...) and the data folder
(notes, projects, tasks.md). One zip per day, checked before it is kept, rotated to 7 daily + 4 weekly.

    python -m linda.backup            back up now
    python -m linda.backup list       show the backups
Restore: unzip one, stop Linda, copy linda.db over ~/LindaData/linda.db (and data/ if needed), start Linda."""
import datetime, os, pathlib, sqlite3, sys, tempfile, time, zipfile

ICLOUD = pathlib.Path.home() / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
PREFIX = "linda-"


def backup_dir(cfg):
    b = (cfg.get("backup") or {}).get("dir") or ""
    if b:
        return pathlib.Path(b).expanduser()
    if ICLOUD.is_dir():                                   # off the Mac's disk: survives a dead disk
        return ICLOUD / "Linda backups"
    return pathlib.Path(cfg["db_path"]).expanduser().parent / "backups"


def _copy_db(src, dst):
    """SQLite's own online backup: a consistent copy even while Linda is writing."""
    s, d = sqlite3.connect(f"file:{src}?mode=ro", uri=True), sqlite3.connect(dst)
    try:
        s.backup(d)
        ok = d.execute("pragma integrity_check").fetchone()[0]
    finally:
        d.close()
        s.close()
    if ok != "ok":
        raise RuntimeError(f"backup copy failed integrity check: {ok}")


def rotate(folder, daily=7, weekly=4, today=None):
    """Keep the newest `daily` backups, plus the newest backup of each of the last `weekly` weeks. -> removed names."""
    today = today or datetime.date.today()
    files = []
    for p in folder.glob(PREFIX + "*.zip"):
        try:
            files.append((datetime.date.fromisoformat(p.stem[len(PREFIX):len(PREFIX) + 10]), p))
        except ValueError:
            continue                                      # not one of ours: never touched
    files.sort(reverse=True)
    keep = {p for _, p in files[:daily]}
    weeks = set()
    for d, p in files:
        wk = d.isocalendar()[:2]
        if (today - d).days < weekly * 7 and wk not in weeks:
            weeks.add(wk)
            keep.add(p)
    removed = []
    for _, p in files:
        if p not in keep:
            p.unlink()
            removed.append(p.name)
    return removed


def run(cfg, store=None):
    """-> path of the new backup. Raises on failure (the caller tells the user)."""
    db = pathlib.Path(cfg["db_path"]).expanduser()
    data = pathlib.Path(cfg.get("data_dir", "data")).expanduser()
    folder = backup_dir(cfg)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{PREFIX}{datetime.date.today()}.zip"
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="linda_backup_") as tmp:
        copy = pathlib.Path(tmp) / "linda.db"
        _copy_db(db, copy)
        part = folder / (out.name + ".part")
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(copy, "linda.db")
            if data.is_dir():
                for f in sorted(data.rglob("*")):
                    if f.is_file() and f.name != ".DS_Store":
                        z.write(f, "data/" + str(f.relative_to(data)))
        with zipfile.ZipFile(part) as z:                  # readable before it replaces anything
            if z.testzip() is not None:
                raise RuntimeError("zip check failed")
        os.replace(part, out)                             # today's second run overwrites the first
    b = cfg.get("backup") or {}
    removed = rotate(folder, b.get("keep_daily", 7), b.get("keep_weekly", 4))
    if store is not None:
        store.set("backup:last", f"{datetime.datetime.now():%Y-%m-%d %H:%M} {out}")
    print(f"[backup] {out} ({out.stat().st_size // 1024} KB, {time.time() - t0:.1f}s)"
          + (f", removed {len(removed)} old" if removed else ""))
    return out


def job(agent):
    """Scheduler job 'backup'. False = failed (retried; the last failure is sent to Telegram)."""
    try:
        run(agent.cfg, agent.store)
        return True
    except Exception as e:
        print("[backup] FAILED:", repr(e))
        job.last_error = e
        return False


def alert(agent):
    """Called once the scheduler gives up for the day."""
    tg = getattr(agent, "tg", None)
    msg = f"⚠️ Daily backup failed: {getattr(job, 'last_error', 'unknown error')!r}. Your data was not backed up today."
    if tg is not None:
        try:
            tg.send(msg)
        except Exception as e:
            print("[backup] could not send the alert:", e)


if __name__ == "__main__":
    from dotenv import load_dotenv
    from linda.config import load
    load_dotenv(pathlib.Path(__file__).resolve().parents[1] / ".env")
    c = load(quiet=True)
    if sys.argv[1:] == ["list"]:
        f = backup_dir(c)
        print(f)
        for p in sorted(f.glob(PREFIX + "*.zip"), reverse=True):
            print(f"  {p.name}  {p.stat().st_size // 1024} KB")
    else:
        run(c)
