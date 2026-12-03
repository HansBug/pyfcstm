"""
Line grammar of the PlantUML text that ``StateMachine.to_plantuml`` writes.

:func:`check_plantuml_document` returns every way a document leaves that
grammar. A document that stays inside it holds ASCII only, declares every alias
once, refers only to declared aliases, closes every block, and lets text from the
model appear only as escaped display text, so that PlantUML shows it literally and
never reads it as syntax.
"""

import re
from typing import Dict, List, Set

_TEXT = r"(?:[A-Za-z0-9 ]|<U\+[0-9A-F]{4,6}>|\\n)*"
_ALIAS = r"[a-z][a-z0-9_]*"
_ENDPOINT = r"(?:\[\*\]|%s)" % _ALIAS
_ARROW = r"(?:-->|-\[#[0-9A-Fa-f]{3}(?:[0-9A-Fa-f]{3})?\]->)"
_POSITION = r"(?:top|bottom) (?:left|center|right)|left|right|center"

_STATE = re.compile(
    r'^ *state "(?P<text>%s)" as (?P<alias>%s)(?: <<[a-z,*]+>>)?(?: #[a-z.;]+)?(?: \{)?$' % (_TEXT, _ALIAS)
)
_NOTE_ALIAS = re.compile(r"^ *note as (?P<alias>%s)$" % _ALIAS)
_TRANSITION = re.compile(
    r"^ *(?P<src>%s) %s (?P<dst>%s)(?: : (?P<label>%s))?$" % (_ENDPOINT, _ARROW, _ENDPOINT, _TEXT)
)
_DESCRIPTION = re.compile(r"^ *(?P<alias>%s) : (?P<text>%s)$" % (_ALIAS, _TEXT))
_LEGEND_OPEN = re.compile(r"^legend (?:%s)$" % _POSITION)
_LEGEND_LINES = (
    re.compile(r"^\|= Variable \|= Type \|= Initial Value \|(?:= Role \|)?$"),
    re.compile(r"^\| %s \| (?:int|float) \| %s \|(?: (?:control|input|param|output) \|)?$" % (_TEXT, _TEXT)),
    re.compile(r"^\*\*Event Scoping\*\*$"),
    re.compile(r"^----$"),
    re.compile(
        r"^<color:#[0-9A-Fa-f]{3}(?:[0-9A-Fa-f]{3})?><U\+25A0></color> \*\*%s\*\* \([0-9]+ transitions\)$" % _TEXT
    ),
    re.compile(r"^  <size:10><color:gray>/%s</color></size>$" % _TEXT),
)
_FIXED_NOTE_LINES = {"effect {", "}", "defines {"}
_DOCUMENT_LINES = {"@startuml", "hide empty description", "", "skinparam state {", "}", "@enduml"}
_SKINPARAM = re.compile(r"^  (?:BackgroundColor|BorderColor|FontStyle)<<(?:pseudo|composite)>> [A-Za-z]+$")


def check_plantuml_document(text: str) -> List[str]:
    """
    List every way ``text`` leaves the grammar of exported PlantUML.

    :param text: A document written by ``StateMachine.to_plantuml``.
    :type text: str
    :return: One message per problem; an empty list means the document is in the grammar.
    :rtype: List[str]
    """
    problems: List[str] = []
    if not text.isascii():
        problems.append("the document holds a non-ASCII character")
    lines = text.split("\n")
    declared: Dict[str, int] = {}
    referenced: Set[str] = set()
    block = None
    for number, line in enumerate(lines, 1):
        where = "line %d %r" % (number, line)
        if block == "note":
            if line.strip() == "end note":
                block = None
                continue
            body = line.strip()
            if body and body not in _FIXED_NOTE_LINES and not body.startswith(("<U+", "**")):
                problems.append("%s: raw text inside a note" % where)
            continue
        if block == "legend":
            if line == "endlegend":
                block = None
            elif not any(item.match(line) for item in _LEGEND_LINES):
                problems.append("%s: not a legend line" % where)
            continue
        if line in _DOCUMENT_LINES or _SKINPARAM.match(line):
            continue
        if line.strip() == "--" or line.strip() == "}":
            continue
        if _LEGEND_OPEN.match(line):
            block = "legend"
            continue
        if line == "note as DefinitionNote" or line.strip() == "note on link":
            block = "note"
            continue
        matched = _STATE.match(line)
        if matched:
            declare(declared, matched.group("alias"), number, problems)
            continue
        matched = _NOTE_ALIAS.match(line)
        if matched:
            declare(declared, matched.group("alias"), number, problems)
            block = "note"
            continue
        matched = _TRANSITION.match(line)
        if matched:
            referenced.update(item for item in (matched.group("src"), matched.group("dst")) if item != "[*]")
            continue
        matched = _DESCRIPTION.match(line)
        if matched:
            referenced.add(matched.group("alias"))
            continue
        problems.append("%s: outside the grammar" % where)
    if block is not None:
        problems.append("the %s block is never closed" % block)
    for alias in sorted(referenced - set(declared)):
        problems.append("alias %r is used but never declared" % alias)
    return problems


def declare(declared: Dict[str, int], alias: str, number: int, problems: List[str]) -> None:
    """Record a declaration and report an alias that is declared twice."""
    if alias in declared:
        problems.append("line %d: alias %r is already declared on line %d" % (number, alias, declared[alias]))
    declared[alias] = number


def decode_plantuml_text(text: str) -> str:
    """
    Turn the ``<U+XXXX>`` escapes of exported PlantUML back into characters.

    The result reads like the text PlantUML draws, so a test can state what a
    diagram shows without spelling out every escape. Line breaks written as the
    two characters ``\\n`` stay as they are.

    :param text: Exported PlantUML text.
    :type text: str
    :return: The text with every code point escape replaced by its character.
    :rtype: str
    """
    return re.sub(r"<U\+([0-9A-F]+)>", lambda match: chr(int(match.group(1), 16)), text)
