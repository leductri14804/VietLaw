"""cli.py - VietLaw in a console, for developing and testing.

    vl                          open the console (type a question, or /help)
    vl ask "..."                full answer, same code path as the app
    vl find "..."               search only: which passages come back
    vl raw "..."                local model only: your system prompt, no law, no search
    vl models | load NAME | unload
    vl google                   Google models your keys may use
    vl settings                 local-model settings and key status
    vl status                   what is up and what is not
    vl run FILE                 many questions, one per line: question => text the answer must contain

Runs the pipeline inside this process. The app does not have to be open, and
code changes count at once. Options such as --temp or --top-p are for that call
only; the saved settings change only with /save. Keys are never printed.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import shlex
import sys
import time
from pathlib import Path
from typing import Any

for stream in (sys.stdout, sys.stderr, sys.stdin):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=stream is not sys.stdin)

VERBOSE = "-v" in sys.argv
if VERBOSE:
    sys.argv.remove("-v")
else:
    logging.disable(logging.CRITICAL)

COLOR = sys.stdout.isatty()


def paint(text: Any, code: str) -> str:
    return f"\x1b[{code}m{text}\x1b[0m" if COLOR else str(text)


dim = lambda t: paint(t, "90")
bold = lambda t: paint(t, "1")
green = lambda t: paint(t, "32")
yellow = lambda t: paint(t, "33")
red = lambda t: paint(t, "31")

# ── Settings: overrides for this console, never written unless asked ──────────

SETTINGS = {  # name on the command line -> (field in the config, type)
    "temp": ("temperature", float), "top-p": ("top_p", float), "top-k": ("top_k", int),
    "min-p": ("min_p", float), "repeat": ("repeat_penalty", float),
    "max": ("max_tokens", int), "ctx": ("context_length", int),
    "think": ("reasoning", str), "system": ("system_prompt", str),
}
session: dict[str, Any] = {}
call_only: dict[str, Any] = {}
history: list[dict] = []
provider = {"provider": "auto", "model": ""}


class _Lazy:
    """The pipeline takes about 6 s to import; --help should not."""

    def __getattr__(self, name: str) -> Any:
        import app_config

        real_get = app_config.get
        if not getattr(app_config, "_cli_wrapped", False):
            def get() -> dict[str, Any]:
                cfg = real_get()
                cfg["lmstudio"].update(session)
                cfg["lmstudio"].update(call_only)
                return cfg

            app_config.get = get
            app_config._cli_wrapped = True
            app_config._cli_real_get = real_get
        import api_server

        self.__dict__.update(api=api_server, config=app_config, pipeline=api_server.pipeline,
                             google=api_server.google_models, memory=api_server.lm_memory)
        if name not in self.__dict__:
            raise AttributeError(name)
        return self.__dict__[name]


vl = _Lazy()


def _body(response: Any) -> dict[str, Any]:
    return json.loads(response.body)


HELP_FOR = {
    "NO_GOOGLE_KEY": "no Google key: add one in the app, Settings",
    "NO_LOCAL_MODEL": "no local model is loaded: vl load NAME",
    "CONTEXT_TOO_SMALL": "context window too small: vl load NAME --ctx 16384",
}


# ── Commands ──────────────────────────────────────────────────────────────────

def _selection(args: argparse.Namespace) -> dict[str, str]:
    name = {"local": "lmstudio"}.get(args.by or "", args.by) or provider["provider"]
    model = args.model or (provider["model"] if name == provider["provider"] else "")
    if name in ("google", "groq", "openrouter") and not model:
        model = vl.config.get()["providers"][name]["model"]
    return {"provider": name, "model": "loaded" if name == "lmstudio" else model}


def _ask(question: str, args: argparse.Namespace, past: list[dict]) -> dict[str, Any]:
    t = time.time()
    result = vl.pipeline.chat(question, verbose=False, history=past, model_selection=_selection(args))
    shown = vl.api.build_chat_presentation(result.answer, result.run_log)
    log = result.run_log
    return {
        "question": question, "seconds": round(time.time() - t, 1),
        "answer": shown.answer, "verdict": shown.verdict, "is_error": shown.is_error,
        "query_type": shown.query_type,
        "sources": [c.so_hieu for c in shown.citations],
        "model": (log.get("decider") or {}).get("model_label"),
        "checked_by": (log.get("faithfulness") or {}).get("verifier_model"),
        "retried": bool(log.get("retry")),
        "passages": [_passage(c) for c in log.get("retrieved_chunks") or []],
        "log_file": str(result.log_path or ""),
    }


def _passage(c: dict[str, Any]) -> dict[str, Any]:
    first = lambda *names: next((c[n] for n in names if c.get(n) not in (None, "")), None)
    return {
        "law": first("so_hieu", "doc_number", "instrument"),
        "article": first("dieu", "article", "article_number"),
        "state": first("hieu_luc_state", "tinh_trang_hieu_luc", "hieu_luc"),
        "score": first("adjusted_score", "score", "hybrid_score"),
        "text": " ".join(str(first("text", "content", "chunk_text", "text_excerpt") or "").split()),
    }


def _print_passages(items: list[dict[str, Any]], width: int = 170, asked: str = "") -> None:
    """One passage can hold several articles: start at the one that was asked for."""
    article = re.search(r"điều\s+(\d+)", asked, re.I)
    for i, p in enumerate(items, 1):
        score = f"{p['score']:.2f}" if isinstance(p["score"], (int, float)) else "-"
        head = " ".join(str(x) for x in (p["law"], f"Điều {p['article']}" if p["article"] else None) if x)
        print(f"  {i}. {bold(head or '?')}  {dim('score ' + score)}  {dim(p['state'] or '')}")
        text = p["text"]
        hit = re.search(rf"Điều {article.group(1)}\s*(?:\[§\])?\s*\.", text) if article else None
        if hit and hit.start() > 0:
            text = "… " + text[hit.start():]
        print(f"     {text[:width]}{'…' if len(text) > width else ''}")


def cmd_ask(args: argparse.Namespace) -> int:
    question = " ".join(args.text)
    failed = 0
    for n in range(args.times):
        r = _ask(question, args, history if args.console else [])
        failed += r["is_error"]
        if args.json:
            print(json.dumps(r, ensure_ascii=False))
            continue
        if args.times > 1:
            print(bold(f"\n[{n + 1} of {args.times}]"))
        answer = r["answer"].replace("[Error] ", "")
        if r["is_error"]:
            print(red("error: " + HELP_FOR.get(answer.strip(), answer)))
        else:
            # The reasoning part is long; the answer comes first without --full.
            if not args.full and "ANSWER:" in answer:
                answer = answer.split("ANSWER:", 1)[1].split("\nCITATIONS:", 1)[0]
            print("\n" + answer.strip())
        print(dim(f"\n{r['verdict']} · {r['model'] or r['query_type']} · {r['seconds']} s"
                  f"{' · second try' if r['retried'] else ''}"
                  f"{' · sources: ' + ', '.join(map(str, r['sources'])) if r['sources'] else ''}"))
        if args.trace:
            print(bold("\nPassages the answer was built from"))
            _print_passages(r["passages"], asked=question)
            print(dim(f"checked by {r['checked_by']} · full log: {r['log_file']}"))
    return 1 if failed else 0


def cmd_find(args: argparse.Namespace) -> int:
    query_vn_law = vl.pipeline.query_vn_law
    t = time.time()
    found = query_vn_law(" ".join(args.text), top_k=args.k)
    items = [_passage(c) for c in found["chunks"]]
    if args.json:
        print(json.dumps({"method": found.get("retrieval_method"), "passages": items}, ensure_ascii=False))
        return 0
    how = found.get("retrieval_method") or "search by meaning and keywords"
    print(dim(f"{len(items)} passages · {how} · {time.time() - t:.1f} s"))
    _print_passages(items, 320, " ".join(args.text))
    return 0


def cmd_raw(args: argparse.Namespace) -> int:
    prompt = " ".join(args.text)
    system = vl.config.get()["lmstudio"]["system_prompt"]
    answers = []
    for n in range(args.times):
        t = time.time()
        r = vl.pipeline._call_lmstudio(system, prompt)
        if not r["ok"]:
            print(red("error: " + HELP_FOR.get(r["error"], str(r["error"]))))
            return 1
        answers.append(r["content"])
        if args.json:
            print(json.dumps({"answer": r["content"], "model": r["model_id"], "seconds": round(time.time() - t, 1)}, ensure_ascii=False))
        else:
            print(("" if args.times == 1 else dim(f"{n + 1}. ")) + r["content"])
    if args.times > 1 and not args.json:
        print(dim(f"{len(set(answers))} different answers out of {len(answers)}"))
    return 0


def _local_models() -> list[dict[str, Any]]:
    return vl.api._lm_list_models(chat_only=True)


def cmd_models(args: argparse.Namespace) -> int:
    ctx = vl.config.get()["lmstudio"]["context_length"]
    rows = sorted(_local_models(), key=lambda m: (not m["loaded"], m["size_bytes"] or 0))
    if args.json:
        print(json.dumps(rows, ensure_ascii=False))
        return 0
    print(dim(f"memory needed with a context of {ctx} tokens"))
    for m in rows:
        e = vl.memory.estimate(m["key"], m["size_bytes"], min(ctx, m["max_context_length"] or ctx))
        fit = {"gpu": green("graphics card"), "ram": yellow("card + RAM, slower"), "too_big": red("too big")}[e["fit"]]
        state = green(f"running, {m['loaded_context_length']} tokens") if m["loaded"] else ""
        print(f"  {m['display_name'][:34]:<35}{e['total_bytes'] / 1024 ** 3:>6.1f} GB  {fit}  {state}\n    {dim(m['key'])}")
    return 0


def cmd_load(args: argparse.Namespace) -> int:
    words = " ".join(args.name).lower().split()
    hits = [m for m in _local_models() if all(w in f"{m['key']} {m['display_name']}".lower() for w in words)]
    exact = [m for m in hits if m["key"].lower() == " ".join(words)]
    hits = exact or hits
    if len(hits) != 1:
        print(red("no model matches" if not hits else "several models match, be more exact:"))
        for m in hits:
            print("  " + m["key"])
        return 1
    ctx = args.ctx or vl.config.get()["lmstudio"]["context_length"]
    ctx = min(ctx, hits[0]["max_context_length"] or ctx)
    print(dim(f"loading {hits[0]['key']} with {ctx} tokens …"))
    r = _body(vl.api.lmstudio_load(vl.api.LmLoadRequest(model=hits[0]["key"], context_length=ctx, confirm=True)))
    ok = r["status"] in ("loaded", "already_loaded")
    print((green if ok else red)(r["status"] if ok else r.get("error", r["status"])))
    return 0 if ok else 1


def cmd_unload(args: argparse.Namespace) -> int:
    running = [m for m in _local_models() if m["loaded"]]
    for m in running:
        r = _body(vl.api.lmstudio_unload(vl.api.LmUnloadRequest(instance_id=m["instance_id"])))
        print(f"{m['key']}: {r['status']}")
    if not running:
        print("no local model is running")
    return 0


def cmd_google(args: argparse.Namespace) -> int:
    found = _body(vl.api.google_model_list(refresh=args.refresh))
    rows = [m for m in found["models"]
            if (args.kind == "all" or m["kind"] == args.kind) and (not args.free or m["free"])]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False))
        return 0
    if not found["keys"]:
        print(red(HELP_FOR["NO_GOOGLE_KEY"]))
        return 1
    for m in rows:
        price = {True: green("free"), False: "paid", None: dim("price not listed")}[m["free"]]
        print(f"  {m['id']:<44}{price}{yellow('  retired by Google') if m['retired'] else ''}")
    print(dim(f"{len(rows)} of {len(found['models'])} models · prices read on {found['prices_read_on']}"))
    return 0


def cmd_settings(args: argparse.Namespace) -> int:
    lm = vl.config.get()["lmstudio"]
    saved = vl.config._cli_real_get()["lmstudio"]
    print(bold("Local model (sent with every question to LM Studio)"))
    for name, (field, _) in SETTINGS.items():
        note = yellow(f"  only in this console, saved: {saved[field]}") if lm[field] != saved[field] else ""
        print(f"  {name:<8}{lm[field]}{note}")
    print(bold("Google keys"))
    for i, k in enumerate(_body(vl.api.google_model_list())["keys"]):
        print(f"  {'primary' if i == 0 else 'backup ' + str(i):<10}…{k['mask'][-4:]}  {k['status']}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    import requests

    def check(name: str, probe: Any) -> bool:
        try:
            print(f"  {green('ok ')}  {name:<16}{probe()}")
            return True
        except Exception as exc:
            print(f"  {red('off')}  {name:<16}{dim(type(exc).__name__ + ': ' + str(exc)[:90])}")
            return False

    def google() -> str:
        keys = _body(vl.api.google_model_list())["keys"]
        good = sum(k["status"] == "ok" for k in keys)
        if not good:
            raise RuntimeError("no working key")
        return f"{good} of {len(keys)} keys work"

    def local() -> str:
        running = [m for m in _local_models() if m["loaded"]]
        return f"running {running[0]['key']}" if running else "reachable, no model loaded"

    needed = [
        check("law database", lambda: f"{vl.pipeline.rag_qdrant_client.get_collection('vn_law').points_count:,} passages"),
        check("Google", google),
    ]
    check("LM Studio", local)
    check("app window", lambda: requests.get("http://127.0.0.1:8000/health", timeout=2).json()["status"])
    return 0 if all(needed) else 1


def cmd_run(args: argparse.Namespace) -> int:
    lines = [l.strip() for l in Path(args.file).read_text(encoding="utf-8-sig").splitlines()]
    tasks = [l for l in lines if l and not l.startswith("#")]
    out = Path(args.out) if args.out else Path(args.file).with_suffix(".results.jsonl")
    passed = checked = errors = 0
    with out.open("w", encoding="utf-8") as fh:
        for i, line in enumerate(tasks, 1):
            question, _, want = (x.strip() for x in line.partition("=>"))
            if i > 1 and args.wait:
                time.sleep(args.wait)  # the free checking service limits questions per minute
            r = _ask(question, args, [])
            r["must_contain"] = want or None
            r["pass"] = None if not want else (not r["is_error"] and want.lower() in r["answer"].lower())
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
            fh.flush()
            errors += r["is_error"]
            checked += r["pass"] is not None
            passed += r["pass"] is True
            mark = red("ERROR") if r["is_error"] else dim("  -  ") if r["pass"] is None else green("pass ") if r["pass"] else red("FAIL ")
            print(f"{mark} {i}/{len(tasks)} {r['seconds']:>5} s  {question[:90]}")
    print(bold(f"{passed} of {checked} passed, {errors} errors") + dim(f" · {out}"))
    return 0 if passed == checked and not errors else 1


# ── Command line ──────────────────────────────────────────────────────────────

def build(console: bool) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="/" if console else "vl", description=__doc__ if not console else None,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", metavar="COMMAND")

    def add(name: str, fn: Any, help_: str, asks: bool = False, as_json: bool = True) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_)
        p.set_defaults(fn=fn, console=console)
        if as_json:
            p.add_argument("--json", action="store_true", help="one JSON object per line")
        if asks:
            p.add_argument("--by", choices=["auto", "google", "groq", "openrouter", "local"], help="who answers")
            p.add_argument("--model", help="exact model name for --by google, groq or openrouter")
        return p

    def add_settings(p: argparse.ArgumentParser) -> None:
        for name, (_, kind) in SETTINGS.items():
            if name != "ctx":
                p.add_argument(f"--{name}", type=kind, help="local model, this call only")

    p = add("ask", cmd_ask, "full answer, as in the app", asks=True)
    p.add_argument("text", nargs="+")
    p.add_argument("--trace", action="store_true", help="show the passages and the log file")
    p.add_argument("--full", action="store_true", help="show the reasoning part too")
    p.add_argument("--times", type=int, default=1)
    add_settings(p)
    p = add("find", cmd_find, "search only")
    p.add_argument("text", nargs="+")
    p.add_argument("-k", type=int, default=5, help="how many passages")
    p = add("raw", cmd_raw, "local model only, no law")
    p.add_argument("text", nargs="+")
    p.add_argument("--times", type=int, default=1)
    add_settings(p)
    add("models", cmd_models, "local models and the memory they need")
    p = add("load", cmd_load, "load a local model (part of its name is enough)", as_json=False)
    p.add_argument("name", nargs="+")
    p.add_argument("--ctx", type=int, help="context size in tokens")
    add("unload", cmd_unload, "stop the local model", as_json=False)
    p = add("google", cmd_google, "Google models your keys may use")
    p.add_argument("--kind", default="general", choices=["all", "general", "image", "video", "audio", "music", "embedding", "agent", "special"])
    p.add_argument("--free", action="store_true")
    p.add_argument("--refresh", action="store_true")
    add("settings", cmd_settings, "local-model settings and key status", as_json=False)
    add("status", cmd_status, "what is up and what is not", as_json=False)
    p = add("run", cmd_run, "many questions from a file", asks=True, as_json=False)
    p.add_argument("file")
    p.add_argument("--out", help="results file, default FILE.results.jsonl")
    p.add_argument("--wait", type=float, default=20, help="seconds between questions, default 20")
    add_settings(p)
    return ap


def execute(ap: argparse.ArgumentParser, argv: list[str]) -> int:
    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help()
        return 0
    call_only.clear()
    for name, (field, _) in SETTINGS.items():
        value = getattr(args, name.replace("-", "_"), None)
        if value is not None and name != "ctx":
            call_only[field] = value
    try:
        return args.fn(args) or 0
    finally:
        call_only.clear()


CONSOLE_HELP = """Type a question to ask it. Follow-up questions remember the conversation.
  /find TEXT        search only              /raw TEXT      local model only
  /by auto|google|groq|openrouter|local      who answers from now on
  /set temp 0.2     change a setting in this console only (temp, top-p, top-k, min-p, repeat, max, think, system)
  /settings         see them                 /save          make them permanent for the app too
  /models  /load NAME --ctx 16384  /unload   /google  /status  /run FILE
  /new              forget the conversation  /exit"""


def console() -> int:
    ap = build(console=True)
    print(bold("VietLaw console") + dim("  /help for commands, /exit to leave"))
    print(dim("starting …"), end="\r", flush=True)
    vl.pipeline
    print(" " * 20, end="\r")
    while True:
        try:
            line = input(paint(f"{'local' if provider['provider'] == 'lmstudio' else provider['provider']} > ", "33")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if not line.startswith("/"):
            words = ["ask", "--", line]
        else:
            try:
                words = shlex.split(line[1:])
            except ValueError:
                words = line[1:].split()
        name = words[0] if words else ""
        try:
            if name in ("exit", "quit"):
                return 0
            if name in ("help", ""):
                print(CONSOLE_HELP)
            elif name == "new":
                history.clear()
                print("conversation forgotten")
            elif name == "by" and len(words) > 1:
                choice = {"local": "lmstudio"}.get(words[1], words[1])
                if choice not in ("auto", "google", "groq", "openrouter", "lmstudio"):
                    print(red("choose auto, google, groq, openrouter or local"))
                else:
                    provider.update(provider=choice, model=words[2] if len(words) > 2 else "")
            elif name == "set" and len(words) > 2 and words[1] in SETTINGS:
                field, kind = SETTINGS[words[1]]
                session[field] = kind(" ".join(words[2:]))
                print(f"{words[1]} = {session[field]} {dim('in this console; /save makes it permanent')}")
            elif name == "set":
                print("/set NAME VALUE, names: " + ", ".join(SETTINGS))
            elif name == "save":
                cfg = vl.config._cli_real_get()
                cfg["lmstudio"].update(session)
                vl.config.save(cfg)
                print("saved: " + (", ".join(session) or "nothing changed"))
                session.clear()
            else:
                execute(ap, words)
        except SystemExit:
            pass  # argparse already explained the mistake
        except KeyboardInterrupt:
            print("\nstopped")
        except Exception as exc:
            print(red(f"{type(exc).__name__}: {exc}"))


if __name__ == "__main__":
    sys.exit(console() if len(sys.argv) == 1 else execute(build(console=False), sys.argv[1:]))
