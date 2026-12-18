"""Step 7 of the chat UI: the colour of code blocks (kt_code), no model, no screen. One sample per language, token by token: html with its css, javascript and php inside,
python (f-strings, decorators), c++ (templates, #include), json (nested), bash ($VAR, pipes), sql, a block that has no label. Then the properties that make it safe: an unknown
language is plain, peek() never changes the state, no character is ever lost or doubled, every token has a colour in every theme.
usage: python test_code_lexers.py"""
import colorsys
import os
import random
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import kt_code  # noqa: E402
import kt_ui  # noqa: E402

ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))


class Colored:
    """a block run through the highlighter line by line; kind(needle) = the token of the characters of `needle` (None: plain, "mixed" when they differ)"""

    def __init__(self, lang, code):
        self.hl = kt_code.LineHighlighter(lang)
        self.lines, self.stacks = [], []
        for ln in code.split("\n"):
            self.lines.append(self.hl.line(ln))
            self.stacks.append(list(self.hl.stack))
        self.chars = []  # (char, token) of the whole block, lines joined by \n
        for runs in self.lines:
            for t, s in runs:
                self.chars += [(c, s[2:] if s else None) for c in t]
            self.chars.append(("\n", None))
        self.text = "".join(c for c, _ in self.chars)

    def kind(self, needle, nth=0, after=None):
        i = -1
        if after:  # look for the needle from the first `after` on
            i = self.text.find(after) - 1
            assert i >= -1 and after in self.text, f"{after!r} is not in the block"
        for _ in range(nth + 1):
            i = self.text.find(needle, i + 1)
            assert i >= 0, f"{needle!r} #{nth} is not in the block"
        kinds = {k for _, k in self.chars[i:i + len(needle)]}
        return kinds.pop() if len(kinds) == 1 else "mixed"

    def kinds(self):
        return {k for _, k in self.chars if k}

    def stack_after(self, needle):
        """the state stack at the end of the line that contains `needle`"""
        return self.stacks[self.text[:self.text.find(needle)].count("\n")]


def many(c, expect, after=None):
    """expect = {needle: token}; the list of what is wrong"""
    return [(n, want, c.kind(n, after=after)) for n, want in expect.items() if c.kind(n, after=after) != want]


# ------------------------------------------------------------------------------------------------------------------------ 1. html with css, javascript and php inside
HTML = '''<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Login page</title>
  <style>
    :root { --main: #4a90d9; }
    body { margin: 0; font-family: "Segoe UI", sans-serif; background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); }
    .card > h1:hover { color: rgba(0, 0, 0, .5); padding: 12px 1.5rem !important; }
    /* a css comment
       over two lines */
    @media (max-width: 600px) {
      .card { width: calc(100% - 2rem); }
    }
  </style>
</head>
<body class="login" data-x='1'>
  <!-- a comment
       over two lines -->
  <form id="f" onsubmit="return go()">
    <input type="text" name="user" required>
    <button>Sign in &amp; go</button>
  </form>
  <script>
    const form = document.getElementById("f");
    // check it
    /* block
       comment */
    function go() {
      let n = 42, s = `x ${n + 1} y
      second line`;
      if (!form.user.value) { alert('empty'); return false; }
      return /ab+c/.test(s) && n > 3.5;
    }
  </script>
  <?php echo "hi $name"; ?>
</body>
</html>'''
c = Colored("html", HTML)
bad = many(c, {"<!DOCTYPE html>": "kw", "<html": "tag", "lang": "attr", '"en"': "str", "<title>": "tag", "Login page": None, "</title>": "tag", "<body": "tag", "data-x": "attr", "'1'": "str",
               "<!-- a comment": "com", "over two lines -->": "com", "<form": "tag", "onsubmit": "attr", '"return go()"': "str", "required": "attr", "&amp;": "esc", "Sign in": None})
check("html: tags, attributes, strings, comments over two lines, entities, plain text between tags", not bad, str(bad))
bad = many(c, {":root": "sel", "--main": "prop", "#4a90d9": "color", "body": "tag", "margin": "prop", "font-family": "prop", '"Segoe UI"': "str", "sans-serif": "val", "linear-gradient": "fn",
               "135deg": "num", "#667eea": "color", "#764ba2": "color", "100%": "num", ".card": "sel", "h1": "tag", ":hover": "attr", "color:": "mixed", "rgba": "fn", "12px": "num", "1.5rem": "num",
               "!important": "kw", "@media": "kw", "max-width": "prop", "600px": "num", "width": "prop", "calc": "fn", "2rem": "num"})
check("html <style>: selector, property, value, colours and units each have their own colour", not bad, str(bad))
check("html <style>: a comment over two lines stays a comment, the rule after it is css again", c.kind("a css comment") == "com" and c.kind("over two lines */") == "com" and c.kind("@media") == "kw")
bad = many(c, {"const": "kw", "getElementById": "fn", '"f"': "str", "// check it": "com", "/* block": "com", "comment */": "com", "function": "kw", "go": "fn", "let": "kw", "42": "num",
               "`x ": "str", "${": "esc", "1": "num", "second line`": "str", "if": "kw", "alert": "fn", "'empty'": "str", "return": "kw", "false": "kw", "/ab+c/": "str", "test": "fn", "3.5": "num"},
            after="<script>")
check("html <script>: keywords, calls, strings, a template literal over two lines, comments, a regex, numbers", not bad, str(bad))
bad = many(c, {"echo": "kw", '"hi ': "str", "$name": "var", "<?php": "tag", "?>": "tag"})
check("html <?php ... ?>: php inside the page", not bad, str(bad))
check("the embedded languages end with their closing tag: after </style> and </script> and ?> the page is html again",
      c.stack_after("</style>") == ["root"] and c.stack_after("</script>") == ["root"] and c.stack_after("<?php") == ["root"] and c.kind("</head>") == "tag" and c.kind("<body") == "tag"
      and c.kind("</body>") == "tag" and c.stacks[-1] == ["root"])
check("inside <style> the stack is css and in <script> it is javascript", "css_root" in c.stack_after(":root") and "js_root" in c.stack_after("const"))
mix = Colored("html", '<STYLE media="screen">a{color:red}</STYLE>\n<script type="module" src="a.js"></script>\n<script>var a = 1</script>\n<p>x</p>')
check("html: upper case tags, attributes on <style>/<script>, one-line blocks and an empty <script> do not get stuck",
      mix.kind("color") == "prop" and mix.kind("red") == "color" and mix.kind("</STYLE>") == "tag" and mix.kind("var") == "kw" and mix.kind("<p>") == "tag"
      and all(s == ["root"] for s in mix.stacks), str(mix.stacks))
open_css = Colored("html", "<style>\na { color: red;")
check("html: a <style> that is cut off in the middle stays css (a streaming answer ends anywhere)", open_css.kind("color") == "prop" and open_css.stacks[-1][:2] == ["root", "css_root"], str(open_css.stacks[-1]))

# ------------------------------------------------------------------------------------------------------------------------ 2. python
PY = '''import os
from typing import List

@dataclass(frozen=True)
class Point(Base):
    """A point
    with two lines."""
    x: int = 0

    @staticmethod
    def dist(self, other: "Point") -> float:
        name = f"point {self.x:>3} {other!r} {{literal}} {len(name) + 1}"
        raw = r"\\d+" + b'bytes' + 'it\\'s'
        # a comment
        return abs(self.x - other.x) + len(name) * 3.5e2 + 0x1F  # trailing'''
c = Colored("python", PY)
bad = many(c, {"import": "kw", "from": "kw", "@dataclass": "deco", "Point": "type", "A point": "str", "with two lines.": "str", "x: int": "mixed", "def": "kw", "dist": "fn",
               '"Point"': "str", "return": "kw", "abs": "fn", "3.5e2": "num", "0x1F": "num", "# a comment": "com", "# trailing": "com", "@staticmethod": "deco", "True": "kw", "(Base):": None})
check("python: imports, decorators, class and def names, a docstring over two lines, numbers, comments", not bad and c.kind("class", after="class Point") == "kw", str(bad))
check("python f-string: the text is a string, {expressions} are code, {{literal}} stays text, the end of the string is found",
      c.kind('f"point ') == "str" and c.kind("point ") == "str" and c.kind("{self") != "str" and c.kind("self") == "var" and c.kind("{{literal}}") == "str" and c.kind("len(name)", 1) == "mixed"
      and c.kind("# a comment") == "com", str((c.kind("{self"), c.kind("self"), c.kind("{{literal}}"))))
check("python f-string: the conversion !r closes the expression, the format spec holds a number", c.kind("!r}") == "esc" and c.kind("3", after=":>") == "num" and c.kind("len", after="{{literal}}") == "fn")
check("python: prefixes r/b and an escaped quote stay inside their string", c.kind('r"\\d+"') in ("str", "mixed") and c.kind("'bytes'") == "str" and c.kind("'it\\'s'") == "str")
check("python: the block ends in the root state (docstring and f-string closed)", c.stacks[-1] == ["root"], str(c.stacks[-1]))
c2 = Colored("py", 'x = """abc\ndef')
check("python: a triple-quoted string that is not closed goes on to the next line", c2.stacks[0] != ["root"] and c2.kind("def") == "str", str(c2.stacks))

# ------------------------------------------------------------------------------------------------------------------------ 3. c++
CPP = '''#include <iostream>
#include "util.h"
#define MAX 10
template <typename T>
class Stack {
public:
    std::vector<int> items;  // items
    void push(const T &v) { items.push_back(v); }
};
int main() {
    /* block
       comment */
    printf("%d\\n", 0x1F);
    auto p = std::make_unique<Stack<int>>();
    return 0;
}'''
c = Colored("cpp", CPP)
bad = many(c, {"#include": "kw", "<iostream>": "str", '"util.h"': "str", "#define": "kw", "template": "kw", "typename": "kw", "class": "kw", "Stack": "type", "public": "kw", "std": "type",
               "vector": "type", "int": "type", "// items": "com", "void": "type", "push": "fn", "const": "kw", "push_back": "fn", "main": "fn", "/* block": "com", "comment */": "com",
               "printf": "fn", '"%d\\n"': "str", "0x1F": "num", "auto": "kw", "make_unique": "fn", "return": "kw", "0;": "mixed"})
check("c++: #include and #define, templates, std:: names, calls, comments over two lines, a string with an escape, numbers", not bad, str(bad))
check("c++: the < of a template and the < of #include are told apart", c.kind("<iostream>") == "str" and c.kind("<typename T>") == "mixed" and c.kind("typename") == "kw")
cu = Colored("cuda", "__global__ void k(float *x, int n) {\n  int i = blockIdx.x * blockDim.x + threadIdx.x;\n  k<<<g, b>>>(x, n);\n}")
check("cuda: __global__ is a keyword, <<< >>> an operator", cu.kind("__global__") == "kw" and cu.kind("<<<") == "op" and cu.kind(">>>") == "op" and cu.kind("float") == "type")

# ------------------------------------------------------------------------------------------------------------------------ 4. json
JSON = '''{
  "name": "kinetrex",
  "version": 1.5,
  "tags": ["moe", "cli"],
  "nested": {"ok": true, "n": null, "list": [1, -2, 3.0e3], "deep": {"a": {"b": "c\\"d"}}}
}'''
c = Colored("json", JSON)
bad = many(c, {'"name"': "prop", '"kinetrex"': "str", '"version"': "prop", "1.5": "num", '"tags"': "prop", '"moe"': "str", '"cli"': "str", '"nested"': "prop", '"ok"': "prop", "true": "kw",
               '"n"': "prop", "null": "kw", '"list"': "prop", "-2": "num", "3.0e3": "num", '"deep"': "prop", '"a"': "prop", '"b"': "prop", '"c\\"d"': "str"})
check("json: keys, string values, numbers, true / null, nested objects and arrays, an escaped quote", not bad, str(bad))
check("json: a value is a string even when it looks like a key (no colon after it)", c.kind('"moe"') == "str" and c.kind('"cli"') == "str")

# ------------------------------------------------------------------------------------------------------------------------ 5. bash
SH = '''#!/bin/bash
# a comment
NAME="world"
echo "hello $NAME and ${HOME}/bin" | grep -i hello > out.txt && ls -la
if [ -f "$FILE" ]; then
  cat $FILE | sort | uniq -c
fi
echo 'no $expansion here' $(date) `id`
for f in *.txt; do wc -l "$f"; done'''
c = Colored("bash", SH)
bad = many(c, {"#!/bin/bash": "com", "# a comment": "com", "NAME": "var", '"world"': "str", "echo": "fn", "hello $NAME": "mixed", "$NAME": "var", "${HOME}": "var", "|": "op", "grep": "fn",
               "-i": "attr", ">": "op", "&&": "op", "ls": "fn", "-la": "attr", "if": "kw", "then": "kw", "fi": "kw", "$FILE": "var", "cat": "fn", "sort": "fn", "uniq": "fn", "-c": "attr",
               "'no $expansion here'": "str", "for": "kw", "do": "kw", "done": "kw", "wc": "fn"})
check("bash: comments, $VAR and ${VAR} (also inside double quotes), pipes and redirects, options, keywords, commands", not bad, str(bad))
check("bash: no expansion inside single quotes, `in` is a keyword", c.kind("$expansion") == "str" and c.kind("in", after="for f") == "kw")

# ------------------------------------------------------------------------------------------------------------------------ 6. sql
SQL = '''-- all adults
SELECT u.id, COUNT(*) AS n, 'it''s' FROM users u
WHERE u.age >= 18 AND u.name like 'a%'
GROUP BY u.id; /* done
   really */ insert into t values (1, NULL);'''
c = Colored("sql", SQL)
bad = many(c, {"-- all adults": "com", "SELECT": "kw", "COUNT": "fn", "AS": "kw", "FROM": "kw", "WHERE": "kw", "18": "num", "AND": "kw", "like": "kw", "'a%'": "str", "GROUP": "kw", "BY": "kw",
               "/* done": "com", "really */": "com", "insert": "kw", "into": "kw", "values": "kw", "NULL": "kw", "1": "num"})
check("sql: keywords in any case, COUNT( as a call, numbers, strings, -- and /* */ comments over two lines", not bad, str(bad))
check("sql: a doubled quote stays in the string", c.kind("'it''s'") == "str")

# ------------------------------------------------------------------------------------------------------------------------ 7. the other languages that are coloured
OTHER = {
    "js": ("const f = (a) => a * 2; // x\nclass A extends B { constructor() { super(); } }", {"const": "kw", "=>": "op", "// x": "com", "class": "kw", "A": "type", "extends": "kw", "super": "kw"}),
    "ts": ("interface P { x: number }\nlet y: string = `a${1}`", {"interface": "kw", "number": "type", "string": "type", "`a": "str", "${": "esc"}),
    "java": ('@Override\npublic static void main(String[] a) { System.out.println("hi"); }', {"@Override": "deco", "public": "kw", "static": "kw", "void": "type", "String": "type", '"hi"': "str"}),
    "cs": ('using System;\nnamespace A { public class B { string s = "x"; } }', {"using": "kw", "namespace": "kw", "class": "kw", "B": "type", "string": "type", '"x"': "str"}),
    "go": ('package main\nfunc main() {\n  x := `a\nb`\n  fmt.Println("hi")\n}', {"package": "kw", "func": "kw", "`a": "str", "b`": "str", "Println": "fn"}),
    "rust": ('#[derive(Debug)]\nfn main() {\n  let s: &\'static str = "hi";\n  println!("x");\n}', {"#[derive(Debug)]": "deco", "fn": "kw", "main": "fn", "let": "kw", "'static": "attr", "str": "type",
                                                                                              '"hi"': "str", "println!": "fn"}),
    "php": ('<?php\n$name = "World";\nfunction greet($n) { return "Hello $n"; } // c\n?>\n<p><?= $name ?></p>', {"<?php": "tag", "$name": "var", '"World"': "str", "function": "kw", "greet": "fn",
                                                                                                           "return": "kw", "// c": "com", "<p>": "tag"}),
    "yaml": ('# config\nname: kinetrex\ntags:\n  - moe\n  - "cli"\nok: true\nn: null', {"# config": "com", "name": "prop", "tags": "prop", '"cli"': "str", "true": "kw", "null": "kw"}),
    "css": ("@media (min-width: 600px) {\n  .a > .b:hover::before { color: #fff; margin: 0 auto !important; }\n}", {"@media": "kw", ".a": "sel", ">": "op", ":hover": "attr", "color": "prop", "#fff": "color",
                                                                                                         "auto": "val", "!important": "kw"}),
    "powershell": ('# list\nGet-ChildItem -Path C:\\tmp | Where-Object { $_.Length -gt 1KB }\n$x = "value $env:PATH"', {"# list": "com", "Get-ChildItem": "fn", "-Path": "attr", "|": "op", "$_": "var", "$x": "var",
                                                                                                           "$env:PATH": "var"}),
    "diff": ("@@ -1,2 +1,2 @@\n context\n-old\n+new", {"@@ -1,2 +1,2 @@": "kw", "context": None, "-old": "del", "+new": "ins"}),
    "ini": ("; c\n[section]\nkey = value\nn = 3", {"; c": "com", "[section]": "tag", "key": "prop", "3": "num"}),
}
for lang, (code, expect) in OTHER.items():
    c = Colored(lang, code)
    bad = many(c, expect)
    check(f"{lang}: {', '.join(list(expect)[:5])} ...", not bad, str(bad))

# ------------------------------------------------------------------------------------------------------------------------ 8. a language that is not known, or has no label
for lang in ("mystery", "", "text", "plaintext", "txt", None, "klingon", "x" * 300, "```", "🙂"):
    hl = kt_code.LineHighlighter(lang)
    runs = hl.line("def x = 3 # not coloured") + hl.peek("partial \"") + hl.line("")
    check(f"unknown language {str(lang)[:12]!r}: plain text, no crash", runs == [("def x = 3 # not coloured", None), ('partial "', None)], str(runs))
check("canonical(): aliases and case", kt_code.canonical("Python") == "python" and kt_code.canonical("py") == "python" and kt_code.canonical("c++") == "c" and kt_code.canonical("html") == "html"
      and kt_code.canonical("JSON") == "json" and kt_code.canonical("zsh") == "sh" and kt_code.canonical("ts") == "ts" and kt_code.canonical("jsx") == "js" and kt_code.canonical(".py") == "python" and kt_code.canonical("diff") == "diff",
      str([kt_code.canonical(x) for x in ("py", "c++", "ts", ".py")]))
check("canonical(): an unknown or empty label is the empty name", kt_code.canonical("mystery") == "" and kt_code.canonical("") == "" and kt_code.canonical(None) == "" and kt_code.canonical("text") == "")

# ------------------------------------------------------------------------------------------------------------------------ 9. guess_language: only for a finished block that had no label
GUESS = {
    "python": "def f(x):\n    return x + 1\n\nprint(f(2))",
    "js": "const a = require('a');\nfunction f(x) { return x => x * 2; }\nconsole.log(f(1));",
    "c": "#include <stdio.h>\nint main() {\n  printf(\"hi\\n\");\n  return 0;\n}",
    "json": '{"a": [1, 2, {"b": null}], "c": "d"}',
    "html": "<div class=\"a\">\n  <p>text</p>\n</div>",
    "sh": "#!/bin/bash\necho $HOME | grep x\nif [ -f a ]; then echo yes; fi",
    "sql": "SELECT a, b FROM t WHERE a > 1 GROUP BY b;",
    "css": ".a { color: red; }\n.b > p { margin: 0; }",
    "yaml": "name: x\nitems:\n  - a\n  - b\n",
    "diff": "--- a/f.py\n+++ b/f.py\n@@ -1,2 +1,2 @@\n-old\n+new",
    "php": "<?php\necho 'hi';",
    "rust": "fn main() {\n    let mut x = 5;\n    println!(\"{}\", x);\n}",
    "go": "package main\n\nfunc main() {\n    x := 1\n    fmt.Println(x)\n}",
}
got = {k: kt_code.guess_language(v) for k, v in GUESS.items()}
want = {"python": "python", "js": "js", "c": "c", "json": "json", "html": "html", "sh": "sh", "sql": "sql", "css": "css", "yaml": "yaml", "diff": "diff", "php": "php", "rust": "rust", "go": "go"}
check("guess_language: one finished block of each language is recognised", got == want, str({k: (got[k], want[k]) for k in want if got[k] != want[k]}))
NOT = ["", "   \n", "Hello world", "Total: 5 items", "just one line of text", "x = 1", "the quick brown fox\njumps over the lazy dog", "1. first\n2. second", "ok", "{not json", "[1, 2"]
check("guess_language: plain text, too little evidence and broken json stay unknown", all(kt_code.guess_language(t) == "" for t in NOT), str([t for t in NOT if kt_code.guess_language(t)]))

# ------------------------------------------------------------------------------------------------------------------------ 10. properties
# peek() looks at the line being written and changes nothing; line() keeps the state for the next line
hl = kt_code.LineHighlighter("python")
hl.line('x = """start')
before = list(hl.stack)
runs = hl.peek("still the string")
check("peek: the line being written is coloured by the state before it, and the state is not changed", runs == [("still the string", "c.str")] and hl.stack == before, str((runs, hl.stack)))
hl2 = kt_code.LineHighlighter("html")
hl2.line("<style>")
a, st = hl2.peek("a { color: red"), list(hl2.stack)
b = hl2.line("a { color: red")
check("peek gives the colours line() gives for the same text, and line() is the one that moves the state", a == b and st == ["root", "css_root"] and hl2.stack == ["root", "css_root", "css_block", "css_value"],
      str((a == b, st, hl2.stack)))
hl3 = kt_code.LineHighlighter("js")
parts = [hl3.peek("const s = `abc") for _ in range(3)]
check("peek twice gives the same answer (no hidden state)", parts[0] == parts[1] == parts[2] and hl3.stack == ["root"])
# a partial line is coloured as far as it goes: every prefix of a line gives a prefix of the colours
line = 'const s = `a ${n + 1} b`; // done "x"'
full = [(c_, k) for t, k in kt_code.LineHighlighter("js").line(line) for c_ in t]
cuts = [i for i in range(1, len(line) + 1)]
bad = []
for i in cuts:
    part = [(c_, k) for t, k in kt_code.LineHighlighter("js").peek(line[:i]) for c_ in t]
    if "".join(c_ for c_, _ in part) != line[:i]:
        bad.append((i, "text"))
check("peek of any prefix of a line returns exactly that text", not bad, str(bad[:3]))
same = sum(1 for i in cuts if [k for _, k in [(c_, k) for t, k in kt_code.LineHighlighter("js").peek(line[:i]) for c_ in t]][:i - 3] == [k for _, k in full][:i - 3])
check("the colour of a partial line agrees with the finished line except for the last few characters (what is still to come)", same >= len(cuts) * 0.9, f"{same}/{len(cuts)}")

# no character is lost or doubled, whatever the text; never an exception, never slow
ALPHA = ['"', "'", "`", "\\", "/", "*", "<", ">", "{", "}", "(", ")", "[", "]", "$", "#", "@", "!", "-", "=", ";", ":", ",", ".", " ", "  ", "\t", "a", "bc", "def", "if", "class", "0", "12.5", "é", "日本",
         "<style>", "</style>", "<script>", "</script>", "<?php", "?>", "<!--", "-->", "/*", "*/", "//", '"""', "${", "{{", "}}", "<<<", "\r"]
LANGS = sorted(set(kt_code.ALIASES.values()) | set(kt_code.LEXERS) | {"diff"})
bad, raised = [], []
t0 = time.perf_counter()
for k in range(400):
    rnd = random.Random(k)
    lang = LANGS[k % len(LANGS)]
    text = "\n".join("".join(rnd.choice(ALPHA) for _ in range(rnd.randint(0, 40))) for _ in range(rnd.randint(1, 6)))
    try:
        hl = kt_code.LineHighlighter(lang)
        for ln in text.split("\n"):
            pk = "".join(t for t, _ in hl.peek(ln))
            out = "".join(t for t, _ in hl.line(ln))
            if out != ln or pk != ln:
                bad.append((k, lang, ln, out))
    except Exception as e:  # noqa: BLE001
        raised.append((k, lang, repr(e), text))
dt = time.perf_counter() - t0
check(f"400 random texts x {len(LANGS)} languages: no exception, every line comes back whole (nothing lost, nothing doubled)", not bad and not raised, str((bad[:1], raised[:1])))
check(f"... and quickly ({dt:.2f} s)", dt < 10, f"{dt:.2f} s")
big = "\n".join(f'    result = compute(a[{i}], "{i}") + 0x{i:x}  # line {i}' for i in range(2000))
t0 = time.perf_counter()
hl = kt_code.LineHighlighter("python")
for ln in big.split("\n"):
    hl.line(ln)
dt = time.perf_counter() - t0
check(f"speed: 2000 lines of python are coloured in {dt * 1000:.0f} ms ({dt / 2000 * 1e6:.0f} us a line)", dt < 3, f"{dt:.2f} s")
long_line = "x = [" + ", ".join(str(i) for i in range(20000)) + "]"
t0 = time.perf_counter()
n = len("".join(t for t, _ in kt_code.LineHighlighter("python").line(long_line)))
dt = time.perf_counter() - t0
check(f"speed: one line of {len(long_line) // 1000}k characters is coloured in {dt * 1000:.0f} ms", n == len(long_line) and dt < 2, f"{dt:.2f} s")
evil = "\"" * 5000 + "'" * 5000 + "`" * 3000 + "/*" * 3000
t0 = time.perf_counter()
for lang in LANGS:
    kt_code.LineHighlighter(lang).line(evil)
dt = time.perf_counter() - t0
check(f"quotes and comment openers by the thousand are no trap for any of the {len(LANGS)} lexers ({dt:.2f} s)", dt < 10, f"{dt:.2f} s")

# ------------------------------------------------------------------------------------------------------------------------ 11. themes
tokens = set()
for lang, (code, _) in OTHER.items():
    tokens |= Colored(lang, code).kinds()
tokens |= Colored("html", HTML).kinds() | Colored("python", PY).kinds() | Colored("cpp", CPP).kinds() | Colored("json", JSON).kinds() | Colored("bash", SH).kinds() | Colored("sql", SQL).kinds()
missing = {name: sorted(tokens - set(theme)) for name, theme in kt_ui.CODE_THEMES.items() if name in ("soft", "vivid") and tokens - set(theme)}
check(f"every token the lexers produce ({len(tokens)}) has a colour in the soft and the vivid theme", not missing, str(missing))
check("the themes are minimal (the default), soft, vivid, mono, none", set(kt_ui.CODE_THEMES) == {"minimal", "soft", "vivid", "mono", "none"}
      and kt_ui.DEFAULTS["code_theme"] == "minimal", str(sorted(kt_ui.CODE_THEMES)))


def lum(rgb):
    def f(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (f(x) for x in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


dark_bgs = [(12, 12, 12), (30, 30, 30), (40, 44, 52)]  # Windows Terminal, VS Code dark, a One Dark terminal
soft = {k: v[:3] for k, v in kt_ui.CODE_THEMES["soft"].items()}
worst = min((contrast(v, bg), k) for k, v in soft.items() for bg in dark_bgs)
check(f"soft theme: every colour is readable on a dark terminal (lowest contrast {worst[0]:.1f}:1 for '{worst[1]}', at least 4:1)", worst[0] >= 4.0, str(worst))
sat = {k: colorsys.rgb_to_hsv(*(x / 255 for x in v))[1] for k, v in soft.items()}
vivid_sat = {k: colorsys.rgb_to_hsv(*(x / 255 for x in v[:3]))[1] for k, v in kt_ui.CODE_THEMES["vivid"].items()}
check(f"soft theme: muted (no colour above {max(sat.values()):.2f} saturation; vivid goes up to {max(vivid_sat.values()):.2f}) and nothing near white",
      max(sat.values()) < 0.62 and max(lum(v) for v in soft.values()) < 0.75, str(sorted(sat.items(), key=lambda kv: -kv[1])[:2]))
check("soft theme: comments are the quietest colour of the theme and italic", min(soft, key=lambda k: contrast(soft[k], (30, 30, 30))) == "com" and "i" in kt_ui.CODE_THEMES["soft"]["com"])
mini = {k: v[:3] for k, v in kt_ui.CODE_THEMES["minimal"].items()}
worst = min((contrast(v, bg), k) for k, v in mini.items() for bg in dark_bgs)
msat = max(colorsys.rgb_to_hsv(*(x / 255 for x in v))[1] for v in mini.values())
check(f"minimal theme: readable on a dark terminal (lowest contrast {worst[0]:.1f}:1), quieter than soft (saturation up to {msat:.2f})", worst[0] >= 4.0 and msat < max(sat.values()), str(worst))
plain_kinds = tokens - set(mini)
check(f"minimal theme: only the shape of the code, its literals and its comments have a colour; {len(plain_kinds)} kinds stay the colour of the text ({', '.join(sorted(plain_kinds))})",
      set(mini) == {"kw", "tag", "sel", "deco", "str", "num", "val", "color", "esc", "ins", "del", "com"} and {"fn", "type", "var", "prop", "attr", "op", "punct"} <= plain_kinds)

kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
res = {}
for name in kt_ui.CODE_THEMES:
    kt_ui.state["code_theme"] = name
    res[name] = [kt_ui.code_sgr(t) for t in ("kw", "str", "nonsense", "")]
kt_ui.state["code_theme"] = "soft"
check("code_sgr: soft/vivid give colour codes, mono/none and an unknown token give none", res["soft"][0].startswith("\x1b[38;2;") and res["vivid"][1].startswith("\x1b[38;2;") and not res["none"][0]
      and not any(res[n][2] or res[n][3] for n in res) and not res["mono"][1].startswith("\x1b[38;2;"), str(res))
kt_ui.init({"mode": "full", "code_theme": "vivid"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
a = kt_ui.state["code_theme"]
kt_ui.init({"mode": "full", "code_theme": "vivid"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille", "KT_CODE_THEME": "mono"})
b = kt_ui.state["code_theme"]
kt_ui.init({"mode": "full", "code_theme": "no-such-theme"}, {"KT_COLOR": "on"})
c_ = kt_ui.state["code_theme"]
check("the theme name comes from the config, the environment wins, a wrong name falls back to the default (minimal)", (a, b, c_) == ("vivid", "mono", "minimal"), str((a, b, c_)))
sys.exit(0 if ok else 1)
