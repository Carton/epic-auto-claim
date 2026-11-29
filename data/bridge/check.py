#!/usr/bin/env python3
"""Static check of the bridge scripts: syntax, and every global a function uses must exist.

Python only notices a missing function at run time, in the branch that calls it; two functions
were once lost that way when a block of claim.py was replaced. Run this after editing:

  ./check.py            checks every .py in this directory
"""
import ast
import builtins
import os
import symtable
import sys

bad = 0
for name in sorted(os.listdir(os.path.dirname(os.path.realpath(__file__)))):
    if not name.endswith(".py"):
        continue
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), name)
    src = open(path).read()
    try:
        ast.parse(src)
    except SyntaxError as e:
        print("%s: syntax error: %s" % (name, e))
        bad += 1
        continue
    module = symtable.symtable(src, name, "exec")
    defined = {s.get_name() for s in module.get_symbols()} | {t.get_name() for t in module.get_children()} | set(dir(builtins))

    def walk(table):
        global bad
        for s in table.get_symbols():
            if s.is_referenced() and s.is_global() and s.get_name() not in defined:
                print("%s: %s() uses undefined global %r" % (name, table.get_name(), s.get_name()))
                bad += 1
        for child in table.get_children():
            walk(child)

    walk(module)
print("ok" if not bad else "%d problem(s)" % bad)
sys.exit(1 if bad else 0)
