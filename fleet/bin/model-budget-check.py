#!/usr/bin/env python3
"""model-budget-check.py --model MODEL [--agy-ok] [--no-cache]

The queue's model budget preflight (lib/model_budget.py). invoke-build.sh and invoke-task.sh call it
before a row's session starts. Prints one JSON object (the decide() result plus "budgets").

Exit 0: a model was chosen (the requested one, or a switch). Exit 3: every pool is spent, row rejected.
Anything unexpected fails open: exit 0 with the requested model and the exception on stderr.

--selftest: the negative control bin/verify-gates.sh runs. It calls this file's main() against a temp
config and fixture readings (MODEL_BUDGET_READINGS_FILE), so it probes nothing and writes no cache.
Spent pools must exit 3; a pool with budget, unknown readings and a disabled check must exit 0.
"""
import argparse
import contextlib
import io
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--agy-ok", action="store_true", help="agy models may run (exec host is the desktop)")
    parser.add_argument("--no-cache", action="store_true")
    args = parser.parse_args(argv)
    try:
        import model_budget
        budgets = model_budget.read_budgets(use_cache=not args.no_cache)
        result = model_budget.decide(args.model, agy_ok=args.agy_ok, budgets=budgets)
        result["budgets"] = budgets
    except Exception as e:  # noqa: BLE001 - fail open
        print(f"model-budget-check: {type(e).__name__}: {e}", file=sys.stderr)
        result = {"model": args.model, "requested": args.model, "switched": False, "rejected": False,
                  "detail": f"model budget check failed open: {e}", "budgets": {}}
    print(json.dumps(result))
    return 3 if result.get("rejected") else 0


def selftest() -> int:
    """Negative control: spent pools must reject (exit 3), and the check must not reject everything."""
    import model_budget

    def reading(remaining):
        return {"remaining": remaining, "window": "Five Hour Limit Remaining", "reset": None}

    def readings(gemini, agy_claude, claude):
        return {"gemini": reading(gemini), "agy-claude": reading(agy_claude), "claude": reading(claude),
                "argon": reading(None)}

    on = {"enabled": True, "min_remaining_pct": 2, "cache_seconds": 120}
    off = dict(on, enabled=False)
    # (name, config, readings, argv, want exit, want model, want switched)
    cases = [
        ("every pool spent rejects", on, readings(0, 0, 0), ["--model", "sonnet", "--agy-ok"], 3, None, False),
        ("every pool at the floor rejects", on, readings(2, 2, 2), ["--model", "sonnet", "--agy-ok"], 3, None, False),
        ("gemini row with every pool spent rejects", on, readings(1, 0, 0.5),
         ["--model", "gemini-4-hydrogen-high", "--agy-ok"], 3, None, False),
        ("claude spent and no agy host rejects", on, readings(100, 100, 0), ["--model", "sonnet"], 3, None, False),
        ("claude spent switches to agy-sonnet", on, readings(100, 100, 0),
         ["--model", "sonnet", "--agy-ok"], 0, "agy-sonnet", True),
        ("budget left runs the row's model", on, readings(100, 100, 100),
         ["--model", "sonnet", "--agy-ok"], 0, "sonnet", False),
        ("just above the floor runs", on, readings(0, 0, 2.1), ["--model", "sonnet", "--agy-ok"], 0, "sonnet", False),
        ("unknown readings fail open", on, readings(None, None, None),
         ["--model", "sonnet", "--agy-ok"], 0, "sonnet", False),
        ("disabled check runs even when spent", off, readings(0, 0, 0),
         ["--model", "sonnet", "--agy-ok"], 0, "sonnet", False),
    ]
    bad = 0
    saved_config, saved_env = model_budget.CONFIG_FILE, os.environ.get(model_budget.READINGS_ENV)
    try:
        with tempfile.TemporaryDirectory(prefix="model-budget-selftest-") as tmp:
            for i, (name, config, fixture, argv, want_rc, want_model, want_switched) in enumerate(cases):
                config_file = os.path.join(tmp, f"config-{i}.json")
                readings_file = os.path.join(tmp, f"readings-{i}.json")
                with open(config_file, "w", encoding="utf-8") as fh:
                    json.dump(config, fh)
                with open(readings_file, "w", encoding="utf-8") as fh:
                    json.dump(fixture, fh)
                model_budget.CONFIG_FILE = type(saved_config)(config_file)
                os.environ[model_budget.READINGS_ENV] = readings_file
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = main(argv)
                try:
                    got = json.loads(out.getvalue())
                except ValueError:
                    got = {}
                ok = (rc == want_rc and got.get("model") == want_model
                      and got.get("switched") is want_switched and got.get("rejected") is (want_rc == 3))
                if want_rc == 3:
                    ok = ok and str(got.get("detail", "")).startswith("no model budget:")
                if not ok:
                    bad += 1
                    print(f"selftest FAIL: {name}: exit {rc}, output {out.getvalue().strip()!r}", file=sys.stderr)
    finally:
        model_budget.CONFIG_FILE = saved_config
        if saved_env is None:
            os.environ.pop(model_budget.READINGS_ENV, None)
        else:
            os.environ[model_budget.READINGS_ENV] = saved_env
    print(f"selftest: {len(cases) - bad} of {len(cases)} cases held")
    return 1 if bad else 0


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(selftest())
    sys.exit(main())
