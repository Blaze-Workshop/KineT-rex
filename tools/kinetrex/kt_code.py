"""kt_code - syntax colour for the code blocks of the chat (stdlib only).

A lexer is a set of states, each a list of (regex, token, action) rules, like Pygments' RegexLexer but small. It works on one line at a time and carries its state (a stack)
from line to line, so a comment, a string or a <style> block that goes on over several lines is coloured right. The chat colours a line when it is complete and keeps it; the
line that is still being written is coloured by peek() on a copy of the state, without committing anything.

  token     what it is                          token   what it is
  kw        keyword                             tag     html tag name        sel    css selector
  str       string                              attr    attribute, option    prop   css property, json key, yaml key
  num       number                              deco    decorator, annotation val   css value
  com       comment                             esc     interpolation        color  css colour
  fn        function (name before a call)       op      operator, pipe       punct  brackets, colons
  type      type, class                         var     variable                     ins, del  the added and removed lines of a diff

Embedded languages: in html the content of <style> is css and of <script> is javascript, <?php ... ?> is php; the closing tag ends them.
A language that is not known, or has no label, is not coloured; guess_language() looks at a finished block and names the language when it is sure enough.
"""

import json
import re


# ----------------------------------------------------------------------------------------------- the engine

class Lexer:
    """rules[state] = [(pattern, token, action)]; a pattern that starts with ^ only matches at the start of the line (after the indent); token is a name, None (plain) or a
    tuple of names for the groups of the pattern; action: pop, pop_all, push:STATE, goto:STATE (several, comma separated). Zero-width rules need an action. eol_pop: states
    that do not go on over the end of a line (a one-line string)"""

    def __init__(self, rules, eol_pop=()):
        self.rules = {}
        for state, rs in rules.items():
            comp = []
            for r in rs:
                pat = r[0]
                bol = pat.startswith("^")
                comp.append((re.compile(pat[1:] if bol else pat), r[1], r[2] if len(r) > 2 else None, bol))
            self.rules[state] = comp
        self.eol_pop = set(eol_pop)

    @staticmethod
    def _act(act, stack):
        for a in act.split(","):
            if a == "pop":
                if len(stack) > 1:
                    stack.pop()
            elif a == "pop_all":
                del stack[1:]
            elif a.startswith("push:"):
                stack.append(a[5:])
            elif a.startswith("goto:"):
                stack[-1] = a[5:]

    def line(self, text, stack, start=0, marks=None):
        """the tokens [(text, token)] of one line from `start` on; stack (a list of states) is updated. marks: a list that receives (position, stack) after every
        token, the points from which the line can be taken up again"""
        out, pos, n, idle = [], start, len(text), 0
        while pos < n:
            for rx, tok, act, bol in self.rules[stack[-1]]:
                if bol and text[:pos].strip():
                    continue
                m = rx.match(text, pos)
                if not m:
                    continue
                end = m.end()
                if end == pos and not act:
                    continue
                if isinstance(tok, tuple):
                    for i, t in enumerate(tok, 1):
                        g = m.group(i)
                        if g:
                            out.append((g, t))
                elif end > pos:
                    out.append((text[pos:end], tok))
                if act:
                    self._act(act, stack)
                idle = idle + 1 if end == pos else 0
                if idle > 16:  # rules that only switch states, round and round: take one character and go on
                    out.append((text[pos], None))
                    end, idle = pos + 1, 0
                pos = end
                break
            else:
                out.append((text[pos], None))
                pos += 1
            if marks is not None:
                marks.append((pos, tuple(stack)))
        while len(stack) > 1 and stack[-1] in self.eol_pop:
            stack.pop()
        merged = []
        for t, k in out:
            if merged and merged[-1][1] == k:
                merged[-1] = (merged[-1][0] + t, k)
            else:
                merged.append((t, k))
        return merged


def words(s, ci=False):
    """one regex for a list of words separated by spaces"""
    return (r"(?i:" if ci else r"(?:") + r"\b(?:" + "|".join(sorted(s.split(), key=len, reverse=True)) + r")\b)"


def ns(prefix, rules):
    """the states of a language under another name, so that it can sit inside another one (css inside html); actions follow"""
    def fix(act):
        if not act:
            return act
        parts = []
        for a in act.split(","):
            parts.append(a[:a.index(":") + 1] + prefix + "_" + a[a.index(":") + 1:] if a.startswith(("push:", "goto:")) else a)
        return ",".join(parts)
    return {prefix + "_" + s: [(r[0], r[1], fix(r[2] if len(r) > 2 else None)) for r in rs] for s, rs in rules.items()}


def closing(rules, rule):
    """the same states, each one with a rule in front that ends the embedded language (</style>, </script>, ?>)"""
    return {s: [rule] + list(rs) for s, rs in rules.items()}


NUM = r"\b(?:0[xX][\da-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?[jJlLuUfFnN]*)\b|\.\d[\d_]*(?:[eE][+-]?\d+)?\b"
STR_DQ = r'"(?:[^"\\]|\\.)*(?:"|$)'
STR_SQ = r"'(?:[^'\\]|\\.)*(?:'|$)"
WS = (r"[ \t]+", None)


# ----------------------------------------------------------------------------------------------- python

PY_KW = ("and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while "
         "with yield None True False")
PY_TYPES = "int str float bool bytes bytearray list dict set frozenset tuple object complex range type"
_PYQ = {"sd": '"', "ss": "'", "s3d": '"""', "s3s": "'''"}


def _py_rules():
    r = {"root": [
        WS,
        (r"#[^\n]*", "com"),
        (r"^@[\w.]+", "deco"),
        (r'(?i:rf|fr|f)"""', "str", "push:fs3d"), (r"(?i:rf|fr|f)'''", "str", "push:fs3s"), (r'(?i:rf|fr|f)"', "str", "push:fsd"), (r"(?i:rf|fr|f)'", "str", "push:fss"),
        (r'(?i:rb|br|r|b|u)?"""', "str", "push:s3d"), (r"(?i:rb|br|r|b|u)?'''", "str", "push:s3s"), (r'(?i:rb|br|r|b|u)?"', "str", "push:sd"), (r"(?i:rb|br|r|b|u)?'", "str", "push:ss"),
        (r"(class)(\s+)(\w+)", ("kw", None, "type")),
        (r"(def)(\s+)(\w+)", ("kw", None, "fn")),
        (words(PY_KW), "kw"),
        (r"\b(?:self|cls)\b", "var"),
        (NUM, "num"),
        (r"\w+(?=\()", "fn"),
        (words(PY_TYPES), "type"),
        (r"\w+", None),
    ]}
    for name, q in _PYQ.items():
        r[name] = [(r"\\.", "str"), (re.escape(q), "str", "pop"), (r"[^\\" + re.escape(q[0]) + r"]+|" + re.escape(q[0]), "str")]
        r["f" + name] = [(r"\{\{|\}\}", "str"), (r"\\.", "str"), (r"\{", "esc", "push:fexpr"), (re.escape(q), "str", "pop"), (r"[^\\{}" + re.escape(q[0]) + r"]+|[{}" + re.escape(q[0]) + r"]", "str")]
    r["fexpr"] = [(r"\}", "esc", "pop"), (r"![rsa]", "esc"), (STR_DQ, "str"), (STR_SQ, "str"), (NUM, "num"), (r"\w+(?=\()", "fn"), (r"\w+", "var"), (r"[^}\w'\"]+", None)]
    return r


PY = Lexer(_py_rules(), eol_pop={"sd", "ss", "fsd", "fss", "fexpr"})


# ----------------------------------------------------------------------------------------------- javascript / typescript

JS_KW = ("async await break case catch class const continue debugger default delete do else export extends false finally for from function if import in instanceof let new null of "
         "return static super switch this throw true try typeof undefined var void while with yield interface enum implements private protected public readonly abstract declare "
         "namespace as")


_JS_RX = r"(/(?![/*\s])(?:[^/\\\n\[]|\\.|\[(?:[^\]\\\n]|\\.)*\])+/[a-z]*)"
JS_REGEX_AFTER_KW = r"(\b(?:return|typeof|case|in|of))(\s*)" + _JS_RX
JS_REGEX_AFTER_OP = r"([(,=:\[!&|?{};])(\s*)" + _JS_RX


TS_TYPES = "string number boolean any unknown never object symbol bigint"


def _js_root(types=""):
    return [
        WS,
        (r"//[^\n]*", "com"),
        (r"/\*", "com", "push:cb"),
        (r"`", "str", "push:tpl"),
        (STR_SQ, "str"), (STR_DQ, "str"),
        (JS_REGEX_AFTER_KW, ("kw", None, "str")), (JS_REGEX_AFTER_OP, (None, None, "str")),  # a / starts a regular expression only after an operator, a bracket or return
        (r"(function\*?)(\s+)(\w+)", ("kw", None, "fn")),
        (r"(class)(\s+)(\w+)", ("kw", None, "type")),
        (words(JS_KW), "kw"),
        (r"\b(?:this|super)\b", "var"),
        (NUM, "num"),
        (r"=>", "op"),
        (r"[A-Za-z_$][\w$]*(?=\s*\()", "fn"),
    ] + ([(words(types), "type")] if types else []) + [
        (r"[A-Z][a-z]\w*", "type"),
        (r"\b[A-Z]\d?\b", "type"),
        (r"[\w$]+", None),
    ]


def _js_rules(types=""):
    return {
        "root": _js_root(types),
        "cb": [(r"\*/", "com", "pop"), (r"[^*]+|\*", "com")],
        "tpl": [(r"\\.", "str"), (r"\$\{", "esc", "push:tplx"), (r"`", "str", "pop"), (r"[^`\\$]+|\$", "str")],
        "tplx": [(r"\}", "esc", "pop")] + _js_root(types),
    }


JS = Lexer(_js_rules())
TS = Lexer(_js_rules(TS_TYPES))


# ----------------------------------------------------------------------------------------------- the c family, java, c#, go, rust

C_KW = ("auto break case catch class const const_cast constexpr continue default delete do dynamic_cast else enum explicit extern false final for friend goto if inline namespace new "
        "noexcept nullptr reinterpret_cast static_cast "
        "operator override private protected public register return sizeof static struct switch template this throw true try typedef typename union using virtual volatile while "
        "__global__ __device__ __host__ __shared__ __constant__ __restrict__ __forceinline__ restrict")
C_TYPES = ("bool char double float int long short signed unsigned void size_t ssize_t ptrdiff_t uint8_t uint16_t uint32_t uint64_t int8_t int16_t int32_t int64_t wchar_t "
           "string vector map set unordered_map unordered_set array pair tuple shared_ptr unique_ptr optional dim3 half float2 float4 int2 int4 cudaError_t")
JAVA_KW = ("abstract assert break case catch class continue default do else enum extends final finally for if implements import instanceof interface native new package private "
           "protected public return static super switch synchronized this throw throws try volatile while true false null var record sealed permits")
JAVA_TYPES = "boolean byte char double float int long short void String Integer Long Double Boolean List Map Set Object Optional Stream"
CS_KW = ("abstract as async await base break case catch checked class const continue default delegate do else enum event explicit extern false finally fixed for foreach goto if "
         "implicit in interface internal is lock namespace new null operator out override params private protected public readonly ref return sealed sizeof stackalloc static struct "
         "switch this throw true try typeof unchecked unsafe using virtual volatile while var get set record init required")
CS_TYPES = "bool byte char decimal double float int long object sbyte short string uint ulong ushort void dynamic Task List Dictionary IEnumerable Action Func"
GO_KW = ("break case chan const continue default defer else fallthrough for func go goto if import interface map package range return select struct switch type var true false nil "
         "iota")
GO_TYPES = "bool byte complex64 complex128 error float32 float64 int int8 int16 int32 int64 rune string uint uint8 uint16 uint32 uint64 uintptr any"
RUST_KW = ("as async await break const continue crate dyn else enum extern false fn for if impl in let loop match mod move mut pub ref return self Self static struct super trait "
           "true type unsafe use where while")
RUST_TYPES = "bool char f32 f64 i8 i16 i32 i64 i128 isize str u8 u16 u32 u64 u128 usize String Vec Option Result Box Rc Arc HashMap"


def clike(kws, types, preproc=False, deco=False, raw=False, rust=False, name_after=("class", "struct", "enum", "union", "interface", "namespace", "record", "trait", "type")):
    """the rules of a language that looks like c: // and /* */ comments, "strings", numbers, keywords, types, calls"""
    root = [WS, (r"//[^\n]*", "com"), (r"/\*", "com", "push:cb")]
    if preproc:
        root += [(r"^(#[ \t]*include)([ \t]*)(<[^>\n]*>|\"[^\"\n]*\")?", ("kw", None, "str")), (r"^#[ \t]*\w+", "kw")]
    if deco:
        root += [(r"@\w+(?:\.\w+)*", "deco")]
    if rust:
        root += [(r"#!?\[[^\]]*\]", "deco")]
    if raw:
        root += [(r"`", "str", "push:raw")]
    root += [(STR_DQ, "str")]
    root += [(r"'(?:\\.|[^'\\\n])'", "str")] if rust else [(r"'(?:\\.|[^'\\\n])+'?", "str")]
    if rust:
        root += [(r"'\w+\b", "attr"), (r"\w+!(?=[(\[{])", "fn")]
    root += [(r"(" + "|".join(name_after) + r")(\s+)([A-Za-z_]\w*)", ("kw", None, "type")),
             (r"(fn|func)(\s+)(\w+)", ("kw", None, "fn")), (words(kws), "kw"), (words(types), "type"), (NUM, "num"), (r"<<<|>>>", "op"), (r"\w+(?=\s*::)", "type"),
             (r"[A-Za-z_]\w*(?=(?:<[\w:\s,*&<>]{0,80}>)?\s*\()", "fn"), (r"[A-Z][a-z]\w*", "type"), (r"\b[A-Z]\d?\b", "type"), (r"\w+", None)]  # make_unique<T>( is a call
    states = {"root": root, "cb": [(r"\*/", "com", "pop"), (r"[^*]+|\*", "com")]}
    if raw:
        states["raw"] = [(r"`", "str", "pop"), (r"[^`]+", "str")]
    return states


C = Lexer(clike(C_KW, C_TYPES, preproc=True))
JAVA = Lexer(clike(JAVA_KW, JAVA_TYPES, deco=True))
CS = Lexer(clike(CS_KW, CS_TYPES, preproc=True))
GO = Lexer(clike(GO_KW, GO_TYPES, raw=True))
RUST = Lexer(clike(RUST_KW, RUST_TYPES, rust=True))


# ----------------------------------------------------------------------------------------------- css

CSS_COLORS = ("white black red green blue yellow orange purple pink gray grey silver gold navy teal maroon cyan magenta lime olive aqua fuchsia brown coral crimson indigo ivory "
              "khaki lavender salmon tan violet turquoise transparent currentcolor beige azure tomato plum orchid")


def _css_rules():
    return {
        "root": [
            (r"\s+", None), (r"/\*", "com", "push:cb"),
            (r"@(?:font-face|page|property|counter-style)\b", "kw", "push:atdecl"), (r"@[\w-]+", "kw", "push:at"),
            (r"\{", "punct", "push:block"), (r"\}", "punct", "pop"),
            (r"^::?[\w-]+(?:\([^)]*\))?", "sel"), (r"[.#][\w-]+", "sel"), (r"::?[\w-]+(?:\([^)]*\))?", "attr"), (r"\[[^\]]*\]", "attr"), (r"\*", "sel"), (r"[>+~,]", "op"),
            (r"%|\d[\w.%]*", "num"), (r"[A-Za-z][\w-]*", "tag"), (r".", None),
        ],
        "at": [(r"\{", "punct", "goto:nest"), (r";", "punct", "pop"), (r"/\*", "com", "push:cb"), (r"[\w-]+(?=\s*:)", "prop"), (r"\d[\w.%]*", "num"), (r"[^{;]", None)],
        "atdecl": [(r"\{", "punct", "goto:block"), (r"[^{]", None)],
        "nest": [(r"\s+", None), (r"/\*", "com", "push:cb"), (r"\}", "punct", "pop"), (r"\{", "punct", "push:block"), (r"^::?[\w-]+(?:\([^)]*\))?", "sel"), (r"[.#][\w-]+", "sel"), (r"::?[\w-]+(?:\([^)]*\))?", "attr"),
                 (r"\[[^\]]*\]", "attr"), (r"\*", "sel"), (r"[>+~,]", "op"), (r"%|\d[\w.%]*", "num"), (r"[A-Za-z][\w-]*", "tag"), (r".", None)],
        "block": [
            (r"\s+", None), (r"/\*", "com", "push:cb"), (r"\}", "punct", "pop"), (r"-?-?[\w-]+(?=\s*:)", "prop"), (r":", "punct", "push:value"), (r";", "punct"), (r"[^\s}]", None),
        ],
        "value": [
            (r"\s+", None), (r"/\*", "com", "push:cb"), (r";", "punct", "pop"), (r"\}", "punct", "pop,pop"), (r"!\s*important", "kw"),
            (r"#[0-9a-fA-F]{3,8}\b", "color"), (STR_DQ, "str"), (STR_SQ, "str"),
            (r"-?(?:\d+\.?\d*|\.\d+)(?:px|em|rem|vh|vw|vmin|vmax|ch|ex|ms|s|deg|rad|turn|fr|pt|cm|mm|in|%)?(?![\w-])", "num"),
            (words(CSS_COLORS, True), "color"), (r"[\w-]+(?=\()", "fn"), (r"[\w-]+", "val"), (r"[^\s;}\w]", "punct"),
        ],
        "cb": [(r"\*/", "com", "pop"), (r"[^*]+|\*", "com")],
    }


CSS = Lexer(_css_rules())


# ----------------------------------------------------------------------------------------------- php

PHP_KW = ("abstract and array as break callable case catch class clone const continue declare default do echo else elseif empty enddeclare endfor endforeach endif endswitch "
          "endwhile extends final finally fn for foreach function global goto if implements include include_once instanceof insteadof interface isset list match namespace new "
          "or print private protected public readonly require require_once return static switch throw trait try unset use var while xor yield true false null")


def _php_rules():
    return {
        "root": [
            WS, (r"//[^\n]*?(?=\?>|$)", "com"), (r"#[^\n]*?(?=\?>|$)", "com"), (r"/\*", "com", "push:cb"), (STR_SQ, "str"), (r'"', "str", "push:dq"), (r"\$\w+", "var"),
            (r"(function)(\s+)(\w+)", ("kw", None, "fn")), (r"(class|interface|trait|extends|implements|new)(\s+)(\w+)", ("kw", None, "type")), (words(PHP_KW, True), "kw"),
            (NUM, "num"), (r"\w+(?=\()", "fn"), (r"[A-Z][a-z]\w*", "type"), (r"\w+", None),
        ],
        "dq": [(r"\\.", "str"), (r'"', "str", "pop"), (r"\$\w+|\{\$[^}]*\}", "var"), (r'[^"\\$]+|\$', "str")],
        "cb": [(r"\*/", "com", "pop"), (r"[^*]+|\*", "com")],
    }


# ----------------------------------------------------------------------------------------------- html (with css, javascript and php inside)

def _html_rules():
    attrs = [
        (r"\s+", None), (r"(/?>)", "tag", "pop"), (r"\"", "str", "push:hqd"), (r"'", "str", "push:hqs"), (r"=", "punct"), (r"[\w:@.#$-]+(?=\s*=)", "attr"),
        (r"[\w:@.#$-]+", "attr"), (r"[^\s>\"'=/]+", "val"), (r"/", None),
    ]
    root = [
        (r"<!--", "com", "push:hcom"), (r"<![\w ]+[^>]*>", "kw"), (r"<\?(?:php|=)?", "tag", "push:php_root"),
        (r"(<)((?i:style))\b", ("tag", "tag"), "push:htag_style"), (r"(<)((?i:script))\b", ("tag", "tag"), "push:htag_script"),  # html tag names are not case sensitive
        (r"(</?)([A-Za-z][\w:-]*)", ("tag", "tag"), "push:htag"), (r"&#?\w+;", "esc"), (r"[^<&]+", None), (r"[<&]", None),
    ]
    states = {
        "root": root,
        "hcom": [(r"-->", "com", "pop"), (r"[^-]+|-", "com")],
        "htag": list(attrs),
        "htag_style": [(r">", "tag", "goto:css_root")] + [a for a in attrs if a[0] != r"(/?>)"] + [(r"/>", "tag", "pop")],
        "htag_script": [(r">", "tag", "goto:js_root")] + [a for a in attrs if a[0] != r"(/?>)"] + [(r"/>", "tag", "pop")],
        "hqd": [(r"\"", "str", "pop"), (r"[^\"]+", "str")],
        "hqs": [(r"'", "str", "pop"), (r"[^']+", "str")],
    }
    states.update(closing(ns("css", _css_rules()), (r"(</)((?i:style))(\s*>)", ("tag", "tag", "tag"), "pop_all")))
    states.update(closing(ns("js", _js_rules()), (r"(</)((?i:script))(\s*>)", ("tag", "tag", "tag"), "pop_all")))
    states.update(closing(ns("php", _php_rules()), (r"\?>", "tag", "pop_all")))
    return states


HTML = Lexer(_html_rules())


# ----------------------------------------------------------------------------------------------- json, yaml, toml / ini, sql, shell

JSON = Lexer({"root": [
    WS, (r'"(?:[^"\\]|\\.)*"(?=\s*:)', "prop"), (STR_DQ, "str"), (r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", "num"), (r"\b(?:true|false|null)\b", "kw"), (r"[{}\[\],:]", "punct"), (r"//[^\n]*", "com"),
    (r".", None),
]})

YAML = Lexer({"root": [
    WS, (r"(?<![^\s])#[^\n]*", "com"), (r"^(---|\.\.\.)", "punct"),
    (r"^((?:-[ \t]+)*)((?:[\w./$-]|\"[^\"]*\"|'[^']*')[^:#\n]*?)([ \t]*)(:)(?=\s|$)", ("punct", "prop", None, "punct")),
    (r"-(?=\s)", "punct"), (STR_DQ, "str"), (r"'(?:[^']|'')*(?:'|$)", "str"), (r"\b(?:true|false|null|yes|no|on|off)\b|~", "kw"), (NUM, "num"), (r"[&*][\w-]+", "var"),
    (r"[|>][+-]?(?=\s*$)", "punct"), (r"\S", None),
]})

INI = Lexer({"root": [
    WS, (r"(?<![^\s])[#;][^\n]*", "com"), (r"^\[[^\]\n]*\]", "tag"), (r"^[\w.\-\"']+(?=[ \t]*=)", "prop"), (r"=", "punct"), (STR_DQ, "str"), (r"'[^']*(?:'|$)", "str"),
    (r"\b(?:true|false)\b", "kw"), (NUM, "num"), (r"\S", None),
]})

SQL_KW = ("select from where group by order having join inner left right outer full cross on as and or not in is null like between exists union all distinct insert into values "
          "update set delete create alter drop table index view database schema primary key foreign references unique default constraint limit offset case when then else end asc "
          "desc with recursive returning begin commit rollback transaction truncate grant revoke if replace using natural over partition window explain analyze")
SQL_TYPES = ("int integer bigint smallint tinyint serial varchar char text boolean bool date time timestamp datetime decimal numeric float double real json jsonb uuid blob "
             "bytea")
SQL = Lexer({"root": [
    WS, (r"--[^\n]*", "com"), (r"/\*", "com", "push:cb"), (r"'(?:[^']|'')*(?:'|$)", "str"), (r'"[^"]*(?:"|$)|`[^`]*(?:`|$)', "var"), (words(SQL_KW, True), "kw"), (words(SQL_TYPES, True), "type"),
    (NUM, "num"), (r"\w+(?=\()", "fn"), (r"\w+", None), (r"[*=<>!]+", "op"),
], "cb": [(r"\*/", "com", "pop"), (r"[^*]+|\*", "com")]})

SH_KW = "if then else elif fi for while until do done case esac in function select return exit local export readonly declare unset shift break continue time"
SH_CMDS = ("echo printf cd ls cat grep sed awk find xargs sort uniq head tail wc cut tr tee curl wget git docker npm npx pip pip3 python python3 node make sudo apt apt-get yum brew "
           "chmod chown mkdir rm cp mv touch source tar zip unzip ssh scp rsync kill ps top df du ln env test true false read set alias which man kubectl terraform cargo go")
_SH_VAR = r"\$\{[^}]*\}|\$\(\(?[^)]*\)?\)?|\$[A-Za-z_]\w*|\$[0-9@#?*$!-]"
SH = Lexer({
    "root": [
        WS, (r"^#![^\n]*", "com"), (r"(?<![^\s;|&(])#[^\n]*", "com"), (_SH_VAR, "var"), (r"'[^']*(?:'|$)", "str"), (r'"', "str", "push:dq"), (r"`[^`]*(?:`|$)", "var"),
        (r"(?<![\w$./-])([A-Za-z_]\w*)(\+?=)", ("var", "op")),
        (r"\|\|?|&&|&|;;?|>>?|<<-?|<|[(){}\[\]]|!", "op"), (r"(?<![\w-])--?[A-Za-z][\w-]*", "attr"), (words(SH_KW), "kw"),
        (r"(?<![\w./-])" + words(SH_CMDS) + r"(?![\w./-])", "fn"), (r"\d+(?![\w.-])", "num"), (r"[\w./~:=@%+,*?-]+", None),
    ],
    "dq": [(r"\\.", "str"), (r'"', "str", "pop"), (_SH_VAR, "var"), (r'[^"\\$]+|\$', "str")],
}, eol_pop=set())

PS_KW = ("begin break catch class continue data do dynamicparam else elseif end enum exit filter finally for foreach function if in param process return switch throw trap try "
         "until using while")
PS = Lexer({
    "root": [
        WS, (r"<#", "com", "push:cb"), (r"#[^\n]*", "com"), (r"\$\{[^}]*\}|\$\w+(?::\w+)?", "var"), (r"'(?:[^']|'')*(?:'|$)", "str"), (r'"', "str", "push:dq"),
        (r"(?<![\w-])-(?:eq|ne|gt|ge|lt|le|like|notlike|match|notmatch|contains|in|and|or|not|is|as|replace|split|join)\b", "op"), (r"(?<![\w-])-[A-Za-z]\w*", "attr"),
        (r"\b[A-Z][a-z]+-[A-Z]\w+\b", "fn"), (words(PS_KW, True), "kw"), (NUM, "num"), (r"\|\|?|&&|[|&;=]", "op"), (r"[\w./\\:~*?-]+", None),
    ],
    "dq": [(r"`.", "str"), (r'""', "str"), (r'"', "str", "pop"), (r"\$\{[^}]*\}|\$\w+(?::\w+)?", "var"), (r'[^"`$]+|\$', "str")],
    "cb": [(r"#>", "com", "pop"), (r"[^#]+|#", "com")],
})


# ----------------------------------------------------------------------------------------------- the languages by name

LEXERS = {"python": PY, "js": JS, "ts": TS, "c": C, "java": JAVA, "cs": CS, "go": GO, "rust": RUST, "css": CSS, "html": HTML, "php": HTML, "json": JSON, "yaml": YAML, "ini": INI, "sql": SQL,
          "sh": SH, "ps": PS}
ALIASES = {
    "py": "python", "python3": "python", "py3": "python", "pyi": "python",
    "js": "js", "javascript": "js", "node": "js", "mjs": "js", "cjs": "js", "jsx": "js", "ts": "ts", "typescript": "ts", "tsx": "ts",
    "c": "c", "h": "c", "cpp": "c", "c++": "c", "cc": "c", "cxx": "c", "hpp": "c", "hh": "c", "cu": "c", "cuh": "c", "cuda": "c", "objc": "c", "arduino": "c", "ino": "c",
    "java": "java", "kotlin": "java", "kt": "java", "scala": "java", "swift": "java", "dart": "java", "groovy": "java",
    "cs": "cs", "csharp": "cs", "c#": "cs", "go": "go", "golang": "go", "rust": "rust", "rs": "rust",
    "css": "css", "scss": "css", "less": "css", "html": "html", "htm": "html", "xml": "html", "svg": "html", "xhtml": "html", "vue": "html", "jinja": "html", "php": "php",
    "json": "json", "jsonc": "json", "json5": "json", "jsonl": "json", "yaml": "yaml", "yml": "yaml", "toml": "ini", "ini": "ini", "cfg": "ini", "conf": "ini", "properties": "ini",
    "sql": "sql", "mysql": "sql", "postgres": "sql", "postgresql": "sql", "sqlite": "sql", "psql": "sql", "plsql": "sql", "tsql": "sql",
    "bash": "sh", "sh": "sh", "shell": "sh", "zsh": "sh", "console": "sh", "shellsession": "sh", "powershell": "ps", "ps1": "ps", "pwsh": "ps", "ps": "ps",
    "diff": "diff", "patch": "diff",
}


def canonical(lang):
    """the name of the lexer for a language label (python, js, c, ..., diff), or "" for one that is not coloured (plain text, unknown)"""
    name = (lang or "").strip().lower().lstrip(".")
    return ALIASES.get(name) or (name if name in LEXERS or name == "diff" else "")


class LineHighlighter:
    """colours a code block line by line. line(text) takes a complete line (no line break) and keeps the state for the next one; peek(text) colours the line that is still being
    written without keeping anything, live(text) the same for a line that grows piece by piece. They return [(text, style)], the style being "c.<token>" for a Screen,
    or None for text that has no colour."""

    SAFE = 160  # the colour of what lies this far behind the end of a growing line is settled (no rule looks further ahead)

    def __init__(self, lang):
        self.name = canonical(lang)
        self.lexer = LEXERS.get(self.name)
        self.stack = ["root"]
        self.started = False
        self._lv = None  # the line being written: [position, the stack there, the style of every character before it]

    def _runs(self, tokens):
        return [(t, ("c." + k) if k else None) for t, k in tokens]

    def _diff(self, text):
        k = {"+": "ins", "-": "del", "@": "kw"}.get(text[:1])
        return [(text, ("c." + k) if k else None)] if text else []

    def _first(self, text, stack):
        """php without its <?php tag starts in php; the first line says"""
        if self.name == "php" and not self.started and text.strip():
            if not text.lstrip().startswith("<"):
                stack.append("php_root")
        return stack

    def line(self, text):
        self._lv = None
        if self.name == "diff":
            return self._diff(text)
        if self.lexer is None:
            return [(text, None)] if text else []
        self._first(text, self.stack)
        if text.strip():
            self.started = True
        return self._runs(self.lexer.line(text, self.stack))

    def peek(self, text):
        if self.name == "diff":
            return self._diff(text)
        if self.lexer is None:
            return [(text, None)] if text else []
        return self._runs(self.lexer.line(text, self._first(text, list(self.stack))))

    def live(self, text, start=0):
        """the colours of text[start:] as [(text, style)], text being the line that is still being written (it only grows until line() takes it). Like peek(), but
        what lies SAFE characters behind the end is coloured once and kept: each call looks at the last SAFE characters and the new ones only"""
        if self.name == "diff" or self.lexer is None:
            return _cut(self.peek(text), start)
        lv = self._lv
        if lv is None or len(text) < lv[0]:
            lv = self._lv = [0, None, []]
        pos, stack, kept = lv
        marks, tail = [], []
        for t, k in self.lexer.line(text, list(stack) if stack is not None else self._first(text, list(self.stack)), start=pos, marks=marks):
            tail.extend([("c." + k) if k else None] * len(t))
        limit = len(text) - self.SAFE
        for p, st in reversed(marks):
            if p <= limit:
                if p > pos:
                    kept.extend(tail[:p - pos])
                    del tail[:p - pos]
                    lv[0], lv[1], pos = p, list(st), p
                break
        out = []
        for i in range(start, len(text)):
            s = kept[i] if i < pos else tail[i - pos]
            if out and out[-1][1] == s:
                out[-1][0].append(text[i])
            else:
                out.append([[text[i]], s])
        return [("".join(cs), s) for cs, s in out]


def _cut(runs, start):
    """the runs of a line from character `start` on"""
    out, i = [], 0
    for t, s in runs:
        if i + len(t) > start:
            out.append((t[max(0, start - i):], s))
        i += len(t)
    return out


# ----------------------------------------------------------------------------------------------- what language is this block?

def guess_language(code):
    """the language of a finished block that had no label, or "" when it is not sure: a few markers per language add up, the best one must be clear"""
    text = code.strip("\n")
    if not text.strip():
        return ""
    head = text.lstrip()
    if head[:1] in "{[":
        try:
            json.loads(text)
            return "json"
        except ValueError:
            pass
    if re.match(r"(diff --git|--- \S+\n\+\+\+ |@@ -\d)", head):
        return "diff"
    if head.startswith("<?php"):
        return "php"
    if re.match(r"<!DOCTYPE|<html|<head|<body|<div|<svg|<\?xml", head, re.I) or (head.startswith("<") and re.search(r"</\w+>", text)):
        return "html"
    scores = {
        "python": [r"^\s*def \w+\(.*\):", r"^\s*(?:from \w[\w.]* )?import [\w., ]+$", r"^\s*class \w+(?:\(.*\))?:", r"\bprint\(", r"^\s*elif ", r"if __name__ ==", r"^\s*@\w+", r"\bself\.", r":\s*$"],
        "js": [r"\bfunction\b", r"\b(?:const|let|var) \w+ =", r"=>", r"console\.\w+\(", r"\brequire\(", r"\bimport .+ from ", r"document\.", r"\bexport (?:default|const|function)"],
        "c": [r"#include\s*[<\"]", r"\bint main\(", r"std::", r"\bprintf\(", r"\bcout\s*<<", r"\btemplate\s*<", r"__global__", r"\b(?:void|int|float|double|char)\s+\*?\w+\(.*\)\s*\{?", r";\s*$"],
        "java": [r"\bpublic (?:static )?(?:void|class|int|String)", r"System\.out\.", r"\bimport java\.", r"@Override", r"\bnew \w+<?[\w<>]*>?\("],
        "cs": [r"\busing System", r"Console\.Write", r"\bnamespace \w+", r"\bpublic (?:static )?(?:void|class|string|int)\b.*\{?", r"\bvar \w+ = new "],
        "go": [r"^package \w+", r"\bfunc \w+\(", r"\bfmt\.\w+\(", r":=", r"\bgo func\("],
        "rust": [r"\bfn \w+", r"\blet mut\b", r"println!\(", r"\bimpl\b", r"->\s*\w+\s*\{", r"\buse std::"],
        "sh": [r"^#!/(?:usr/)?bin/(?:env )?(?:ba)?sh", r"\$\w+|\$\{\w+\}", r"^\s*(?:echo|cd|ls|sudo|apt|pip|npm|git|curl|export|mkdir|cat|grep)\b", r"\s\|\s", r"^\$ ", r"\bfi\b|\bdone\b|\bthen\b"],
        "sql": [r"(?i)\bselect\b.+\bfrom\b", r"(?i)\binsert into\b", r"(?i)\bcreate table\b", r"(?i)\bupdate\b.+\bset\b", r"(?i)\bdelete from\b", r"(?i)\bwhere\b", r"(?i)\bgroup by\b|\border by\b"],
        "css": [r"^[\w.#:\[\]>*, -]+\s*\{", r"^\s*[\w-]+:\s*[^;{}]+;\s*$", r"^\s*\}\s*$", r"@media|@import|@font-face", r"\{\s*[\w-]+\s*:\s*[^;{}]+;"],
        "yaml": [r"^[\w-]+:\s*(?:\S.*)?$", r"^\s*- \w", r"^---\s*$"],
        "ps": [r"\b(?:Get|Set|New|Remove|Write)-\w+", r"\$\w+\s*=", r"\|\s*(?:Where|Select|ForEach)-?\w*"],
    }
    best, second = ("", 0), 0
    for lang, pats in scores.items():
        s = sum(1 for p in pats if re.search(p, text, re.M))
        if s > best[1]:
            best, second = (lang, s), best[1]
        elif s > second:
            second = s
    return best[0] if best[1] >= 2 and best[1] > second else ""
