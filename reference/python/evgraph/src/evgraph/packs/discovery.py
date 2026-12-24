"""Finds installed framework packs, chooses one and checks that its rules are there.

A package announces its packs under the "evgraph.packs" entry point group. The entry point names the
package; every JSON file directly in it is a pack, and the framework's name comes only from the file.
"""

from __future__ import annotations

import re
from importlib import import_module, resources
from importlib.metadata import EntryPoint, entry_points

from evgraph.discovery import discover_rules
from evgraph.packs.model import Pack, PackError
from evgraph.packs.oscal import read_framework, read_header, read_pack
from evgraph_core import Rule, rule_strength

PACK_GROUP = "evgraph.packs"

_NUMBER = re.compile(r"[0-9]+")
_WRITE_IT_SO = "write --framework NAME or --framework NAME@VERSION"


def installed_files() -> list[tuple[str, bytes]]:
    """The origin, "<package>/<file>", and the content of every installed pack."""
    found: dict[str, list[tuple[str, bytes]]] = {}
    for entry_point in sorted(entry_points(group=PACK_GROUP), key=lambda ep: (ep.value, ep.name)):
        try:
            module = entry_point.module
            if module not in found:
                found[module] = _files_in(module)
        except Exception as error:  # importing a package runs its code, which can raise anything
            raise _unreadable(entry_point, error) from error
    return [pack for packs in found.values() for pack in packs]


def _files_in(package: str) -> list[tuple[str, bytes]]:
    # For a plain module, newer Pythons would give the folder around it, with other projects' files.
    if not hasattr(import_module(package), "__path__"):
        raise ValueError(f"{package} is not a package")
    entries = sorted(resources.files(package).iterdir(), key=lambda entry: entry.name)
    return [
        (f"{package}/{entry.name}", entry.read_bytes())
        for entry in entries
        if entry.name.endswith(".json") and entry.is_file()
    ]


def _unreadable(entry_point: EntryPoint, error: Exception) -> PackError:
    return PackError(
        f"the packs of the entry point '{entry_point.name} = {entry_point.value}' cannot be read "
        f"({type(error).__name__}: {error})"
    )


def choose_pack(framework: str | None, files: list[tuple[str, bytes]]) -> Pack | None:
    """The pack that `framework`, NAME or NAME@VERSION, asks for; without it, the only framework there is.

    Without a version it is the newest one. None means that no pack is used: `framework` is "none", or
    nothing was asked for and nothing is installed.
    """
    if _is_none(framework):
        return None
    name = version = None
    if framework is not None:
        name, at, version = framework.casefold().partition("@")
        if not name or (at and not version) or "@" in version:
            raise PackError(_WRITE_IT_SO)
    installed, unreadable = _headers(files)
    if name is None and unreadable:
        raise unreadable[0][2]

    if name is None:
        frameworks = sorted({found for found, _, _, _ in installed})
        if not frameworks:
            return None
        if len(frameworks) > 1:
            raise PackError(
                f"several frameworks are installed: {', '.join(frameworks)}. "
                "Choose one with --framework NAME."
            )
        name = frameworks[0]

    matching = [
        (found_version, origin, content)
        for found, found_version, origin, content in installed
        if found == name and (not version or found_version.casefold() == version)
    ]
    # A broken file of this framework may be the newest one, or the asked version.
    for found, _, error in unreadable:
        if found == name and not (version and matching):
            raise error
    if not matching:
        message = f'no framework "{framework}" is installed. Installed: {_listed(installed)}.'
        nameless = ", ".join(origin for found, origin, _ in unreadable if found is None)
        if nameless:
            message += f" Could not be read: {nameless}."
        raise PackError(message)

    newest = max(_version_key(found_version) for found_version, _, _ in matching)
    chosen = sorted(entry for entry in matching if _version_key(entry[0]) == newest)
    found_version, origin, content = chosen[0]
    if len(chosen) > 1:
        origins = " and ".join(sorted(entry[1] for entry in chosen))
        raise PackError(f"the framework {name} {found_version} is installed more than once: {origins}")
    return read_pack(content, origin)


def _is_none(framework: str | None) -> bool:
    return framework is not None and framework.casefold() == "none"


def _headers(
    files: list[tuple[str, bytes]],
) -> tuple[list[tuple[str, str, str, bytes]], list[tuple[str | None, str, PackError]]]:
    """Framework, version, origin and content of each readable file.

    For each other file: the framework it says it is for, if any, its origin and what is wrong with it.
    """
    headers = []
    unreadable = []
    for origin, content in files:
        try:
            framework, version, _ = read_header(content, origin)
        except PackError as error:
            named = read_framework(content)
            unreadable.append((None if named is None else named.casefold(), origin, error))
        else:
            headers.append((framework, version, origin, content))
    return headers, unreadable


def _version_key(version: str) -> tuple[tuple[int, int, str], ...]:
    """Orders versions by their dot-separated parts. At the same place a number is above text.

    Numbers are compared by length and digits, which works however long they are.
    """
    key = []
    for part in version.casefold().split("."):
        if _NUMBER.fullmatch(part):
            digits = part.lstrip("0")
            key.append((1, len(digits), digits))
        else:
            key.append((0, 0, part))
    return tuple(key)


def _listed(installed: list[tuple[str, str, str, bytes]]) -> str:
    packs = {(framework, version) for framework, version, _, _ in installed}
    ordered = sorted(packs, key=lambda pack: (pack[0], _version_key(pack[1]), pack[1]))
    return ", ".join(f"{framework} {version}" for framework, version in ordered) or "none"


def check_rules(pack: Pack, rules: list[Rule]) -> None:
    """Raises PackError unless every linked rule is installed once and is as strong as the pack says."""
    for task in pack.tasks:
        for link in task.rules:
            where = f"the pack {pack.origin} is broken: {task.id}:"
            matching = [rule for rule in rules if rule.id == link.rule_id]
            if not matching:
                raise PackError(f"{where} the rule {link.rule_id!r} is not installed")
            if len(matching) > 1:
                raise PackError(f"{where} the rule {link.rule_id!r} is registered more than once")
            try:
                strength = rule_strength(matching[0])
            except TypeError as error:
                raise PackError(f"{where} {error}") from error
            if strength is None:
                raise PackError(f"{where} the rule {link.rule_id!r} states no evidence strength")
            # The strongest has the lowest number.
            if link.strength is not None and strength > link.strength:
                raise PackError(f"{where} the rule {link.rule_id!r} is weaker than the link says")


def load_framework(framework: str | None = None) -> Pack | None:
    """The pack to use, chosen among the installed ones and checked against the installed rules."""
    if _is_none(framework):
        return None
    pack = choose_pack(framework, installed_files())
    if pack is not None:
        check_rules(pack, discover_rules())
    return pack
