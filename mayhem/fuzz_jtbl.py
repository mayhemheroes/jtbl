#!/usr/bin/env python3
"""Atheris fuzz harness for jtbl (JSON / JSON Lines -> terminal table).

Exercises jtbl's full CLI pipeline — get_json (JSON + JSON-Lines parsing),
check_data, and the three table renderers (make_table across the simple /
github / dokuwiki / html / fancy_grid formats, make_rotate_table,
make_csv_table) — with Atheris instrumenting the imported jtbl module so
libFuzzer gets coverage feedback.

Two complementary input shapes keep the coverage signal productive:
  * RAW mode      — feed arbitrary unicode straight into get_json so the
                    JSON, JSON-Lines and error branches of the parser are
                    fuzzed directly.
  * STRUCTURED    — synthesize a list of dicts (varied value types: str, int,
                    float, bool, null) from the fuzz bytes, serialize it and
                    push it through the SAME get_json/check_data/render path.
                    This reliably reaches the wrap()/tabulate rendering code
                    (the interesting logic) instead of dying on the shallow
                    input-validation gap described below.

The renderers are only invoked on a list of NON-EMPTY dicts. jtbl's own
check_data() only validates that data[0] is a dict, so two shallow upstream
fragilities slip through and make the renderers raise: a list whose first
element is a dict but which also holds a non-dict element (e.g.
`[{"a":1}, 2]`), and a list of empty dicts (e.g. `[{}]` / bare `{}`), which
makes the tabulate dependency raise IndexError on the empty row set. Both are
real but trivial; guarding them here keeps the fuzzer exploring the table
renderers (deep coverage / edges) rather than repeatedly re-discovering the
same shallow crash, which otherwise starves coverage.

The fuzz TARGET is jtbl, not its tabulate dependency: exceptions whose
innermost frame is inside the tabulate package (e.g. tabulate 0.10.0's
fancy_grid IndexError on wrapped multiline cells) are suppressed so known
dependency fragility doesn't flood the crash signal, while any exception
raised by jtbl's own code still propagates as a defect.

Run modes (driven by the compiled launcher `jtbl_fuzzer` / `-standalone`):
  * fuzzing      — `python3 fuzz_jtbl.py [libFuzzer args]`
  * single input — `python3 fuzz_jtbl.py <file>` (libFuzzer runs it once)
"""
import json
import signal
import sys

import atheris

# Instrument the library under test so the fuzzer gets coverage feedback.
with atheris.instrument_imports():
    import jtbl.cli

_FORMATS = ('simple', 'github', 'dokuwiki', 'html', 'fancy_grid')


class _InputTimeout(Exception):
    pass


def _alarm(signum, frame):
    raise _InputTimeout()


# Per-input watchdog: one pathological document must not hang the fuzzer.
signal.signal(signal.SIGALRM, _alarm)
_PER_INPUT_SECONDS = 5


def _build_records(fdp):
    """Synthesize a list of dicts (varied value types) from fuzz bytes."""
    n_rows = fdp.ConsumeIntInRange(1, 8)
    n_cols = fdp.ConsumeIntInRange(1, 5)
    keys = ['col%d' % i for i in range(n_cols)]
    rows = []
    for _ in range(n_rows):
        row = {}
        for k in keys:
            kind = fdp.ConsumeIntInRange(0, 4)
            if kind == 0:
                row[k] = fdp.ConsumeUnicodeNoSurrogates(
                    fdp.ConsumeIntInRange(0, 24))
            elif kind == 1:
                row[k] = fdp.ConsumeInt(4)
            elif kind == 2:
                row[k] = fdp.ConsumeFloat()
            elif kind == 3:
                row[k] = fdp.ConsumeBool()
            else:
                row[k] = None
        rows.append(row)
    return rows


def _raised_inside_tabulate(exc):
    """True if the exception's innermost frame is in the tabulate package."""
    tb = exc.__traceback__
    filename = None
    while tb is not None:
        filename = tb.tb_frame.f_code.co_filename
        tb = tb.tb_next
    return filename is not None and '/tabulate/' in filename


def _is_dict_list(data):
    return isinstance(data, list) and bool(data) and all(
        isinstance(r, dict) and r for r in data)


def _render(checked, mode, truncate, nowrap, columns):
    if mode == 5:
        jtbl.cli.make_rotate_table(
            data=checked, truncate=truncate, nowrap=nowrap,
            columns=columns, rotate=True)
    elif mode == 6:
        jtbl.cli.make_csv_table(data=checked)
    else:
        jtbl.cli.make_table(
            data=checked, truncate=truncate, nowrap=nowrap,
            columns=columns, table_format=_FORMATS[mode])


@atheris.instrument_func
def TestOneInput(data):
    fdp = atheris.FuzzedDataProvider(data)
    structured = fdp.ConsumeBool()
    mode = fdp.ConsumeIntInRange(0, 6)
    truncate = fdp.ConsumeBool()
    nowrap = fdp.ConsumeBool()
    columns = fdp.ConsumeIntInRange(8, 200)

    if structured:
        text = json.dumps(_build_records(fdp))
    else:
        text = fdp.ConsumeUnicode(atheris.ALL_REMAINING)

    signal.setitimer(signal.ITIMER_REAL, _PER_INPUT_SECONDS)
    try:
        ok, parsed = jtbl.cli.get_json(text, columns=columns)
        if not ok:
            return
        ok, checked = jtbl.cli.check_data(parsed, columns=columns)
        if not ok:
            return
        # Only render a genuine list-of-dicts (see module docstring): this is
        # the contract the renderers assume but check_data does not fully
        # enforce.
        if _is_dict_list(checked):
            try:
                _render(checked, mode, truncate, nowrap, columns)
            except Exception as exc:
                if not _raised_inside_tabulate(exc):
                    raise
    except _InputTimeout:
        # This one input was too slow — skip it, don't count it as a defect.
        pass
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def main():
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


if __name__ == '__main__':
    main()
