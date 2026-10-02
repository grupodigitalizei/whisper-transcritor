"""Scanner mínimo de JS usado pelos testes e pelos scripts de divisão do front."""
"""Scanner mínimo de JS: profundidade de chaves/parênteses no início de cada linha,
ignorando strings, template literals, comentários e regex."""
import re

def depths(src):
    """Retorna lista depth_at_line_start[i] (i = índice da linha, 0-based) e
    in_comment_or_string_at_line_start[i]."""
    n = len(src)
    i = 0
    depth = 0
    stack = []  # para template literals: 'T' marcador de ${ com depth
    line_depth = [0]
    line_in = [False]
    state = None  # None, 'line', 'block', "'", '"', '`'
    tpl_stack = []  # depths onde ${ foi aberto
    prev_sig = ''  # último char significativo
    while i < n:
        c = src[i]
        if c == '\n':
            if state == 'line':
                state = None
            line_depth.append(depth)
            line_in.append(state in ('block', '`', "'", '"'))
            i += 1
            continue
        if state == 'line':
            i += 1; continue
        if state == 'block':
            if src.startswith('*/', i):
                state = None; i += 2; continue
            i += 1; continue
        if state in ("'", '"'):
            if c == '\\': i += 2; continue
            if c == state: state = None; prev_sig = c
            i += 1; continue
        if state == '`':
            if c == '\\': i += 2; continue
            if c == '`': state = None; prev_sig = c; i += 1; continue
            if src.startswith('${', i):
                tpl_stack.append(depth); depth += 1; state = None; i += 2; prev_sig = '{'; continue
            i += 1; continue
        # código
        if src.startswith('//', i): state = 'line'; i += 2; continue
        if src.startswith('/*', i): state = 'block'; i += 2; continue
        if c in ("'", '"'): state = c; i += 1; continue
        if c == '`': state = '`'; i += 1; continue
        if c == '/':
            # regex?
            if prev_sig in ('', '(', ',', '=', ':', '[', '!', '&', '|', '?', '{', '}', ';', '+', '-', '*', '%', '<', '>', '~', '^') or re.search(r'(return|typeof|case)\s*$', src[max(0,i-8):i]):
                j = i + 1; incls = False
                while j < n and src[j] != '\n':
                    if src[j] == '\\': j += 2; continue
                    if src[j] == '[': incls = True
                    elif src[j] == ']': incls = False
                    elif src[j] == '/' and not incls: break
                    j += 1
                i = j + 1; prev_sig = ')'; continue
        if c in '{([':
            depth += 1
        elif c in '})]':
            depth -= 1
            if c == '}' and tpl_stack and tpl_stack[-1] == depth:
                tpl_stack.pop(); state = '`'; i += 1; continue
        if not c.isspace(): prev_sig = c
        i += 1
    return line_depth, line_in

DECL = re.compile(r"^\s*(?:async\s+function\s*\*?\s*|function\s*\*?\s*|class\s+|let\s+|const\s+|var\s+)([A-Za-z_$][\w$]*)")

def toplevel_decls(src):
    ld, li = depths(src)
    lines = src.split('\n')
    out = []
    for k, l in enumerate(lines):
        if ld[k] == 0 and not li[k]:
            m = DECL.match(l)
            if m: out.append(m.group(1))
    return out
