"""Loads roles, skills and flows from the spec files and config/runtime.yaml. Nothing is hardcoded."""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any

import yaml

from agent.shared.kernel import DomainError
from agent.workflow.domain.model import FlowStep, Role, Skill, SkillFlow, TicketStatus


def read_front_matter(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise DomainError(f"{path}: missing YAML front matter (--- ... ---)")
    end = text.find("\n---", 4)
    if end < 0:
        raise DomainError(f"{path}: front matter is not closed with ---")
    try:
        meta = yaml.safe_load(text[4:end]) or {}
    except yaml.YAMLError as exc:
        raise DomainError(f"{path}: invalid front matter: {exc}") from exc
    if not isinstance(meta, dict):
        raise DomainError(f"{path}: front matter must be a mapping")
    return meta, text[end + 4 :].lstrip("\n")


_STEP_KEYS = {"role", "purpose", "produces", "next_status", "gate", "shared_docs"}


class FileSpecRepository:
    def __init__(self, repo_root: Path, specs: dict[str, Any], flows: dict[str, Any], preamble: str) -> None:
        self.roles_dir = repo_root / str(specs.get("roles_dir", "agents"))
        self.skills_dir = repo_root / str(specs.get("skills_dir", "skills"))
        self.shared_dir = repo_root / str(specs.get("shared_dir", "skills/_shared"))
        self._flows_raw = flows or {}
        self._preamble = preamble or ""

    @cache  # noqa: B019 - the repository lives as long as the process; specs do not change mid-run
    def roles(self) -> dict[str, Role]:
        if not self.roles_dir.is_dir():
            raise DomainError(f"roles directory not found: {self.roles_dir}")
        roles: dict[str, Role] = {}
        for path in sorted(self.roles_dir.glob("*.md")):
            meta, body = read_front_matter(path)
            name = str(meta.get("name") or "")
            if name != path.stem:
                raise DomainError(f"{path}: front matter name '{name}' must match the file name '{path.stem}'")
            roles[name] = Role(name, str(meta.get("description", "")), body, str(meta.get("model", "")))
        return roles

    @cache  # noqa: B019
    def skills(self) -> dict[str, Skill]:
        if not self.skills_dir.is_dir():
            raise DomainError(f"skills directory not found: {self.skills_dir}")
        skills: dict[str, Skill] = {}
        for path in sorted(self.skills_dir.glob("*/SKILL.md")):
            meta, body = read_front_matter(path)
            name = str(meta.get("name") or "")
            if name != path.parent.name:
                raise DomainError(f"{path}: front matter name '{name}' must match the folder '{path.parent.name}'")
            skills[name] = Skill(name, str(meta.get("description", "")), body, str(meta.get("argument-hint", "")))
        return skills

    @cache  # noqa: B019
    def flows(self) -> dict[str, SkillFlow]:
        flows: dict[str, SkillFlow] = {}
        for name, raw in self._flows_raw.items():
            where = f"config flows.{name}"
            if not isinstance(raw, dict) or not isinstance(raw.get("steps"), list):
                raise DomainError(f"{where}: needs 'skill' and a list of 'steps'")
            steps = []
            for i, step in enumerate(raw["steps"], 1):
                if not isinstance(step, dict):
                    raise DomainError(f"{where} step {i}: must be a mapping")
                unknown = set(step) - _STEP_KEYS
                if unknown:
                    raise DomainError(f"{where} step {i}: unknown keys {sorted(unknown)}")
                for key in ("role", "purpose", "produces"):
                    if not step.get(key):
                        raise DomainError(f"{where} step {i}: '{key}' is required")
                steps.append(
                    FlowStep(
                        role=str(step["role"]),
                        purpose=str(step["purpose"]),
                        produces=str(step["produces"]),
                        next_status=_status(step.get("next_status"), where),
                        gate=step.get("gate"),
                        shared_docs=tuple(str(d) for d in step.get("shared_docs") or ()),
                    )
                )
            start = _status(raw.get("start_status", "todo"), where) or TicketStatus.TODO
            flows[name] = SkillFlow(str(name), str(raw.get("skill", name)), tuple(steps), start)
        return flows

    def shared_doc(self, name: str) -> str:
        path = self.shared_dir / f"{name}.md"
        if "/" in name or not path.is_file():
            raise DomainError(f"shared doc '{name}' not found at {path}")
        return path.read_text(encoding="utf-8")

    def preamble(self) -> str:
        if not self._preamble.strip():
            raise DomainError("config prompt.preamble is empty")
        return self._preamble


def _status(value: Any, where: str) -> TicketStatus | None:
    if value in (None, ""):
        return None
    try:
        return TicketStatus(str(value))
    except ValueError:
        raise DomainError(f"{where}: unknown status '{value}' (use {[s.value for s in TicketStatus]})") from None
