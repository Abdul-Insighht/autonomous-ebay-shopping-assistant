"""Evidence-only, redacted search artifacts shared by API and mobile execution."""
import json
import uuid
from pathlib import Path
from artemis.core.paths import runtime_directory


def redact(value):
    if isinstance(value, dict):
        return {k: ("[REDACTED]" if k.lower() in {"input", "q", "query", "user_query", "search_query", "raw_query", "original_query", "utterance", "prompt", "speech_response", "source_text"}
                or any(s in k.lower() for s in
                ("token", "authorization", "cookie", "password", "api_key", "address", "email"))
                else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


class DiagnosticRun:
    def __init__(self, trace_id=None):
        self.trace_id = trace_id or "search-" + uuid.uuid4().hex
        self.path = runtime_directory() / "test_diagnostics" / self.trace_id
        self.path.mkdir(parents=True, exist_ok=True)
        for name in ("request", "compiled", "execution", "final"):
            if not (self.path / (name + ".json")).exists():
                self.write(name, {"status": "INCONCLUSIVE", "reason": "Stage not observed"})

    def write(self, stage, data):
        target = self.path / (stage + ".json")
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(redact({"trace_id": self.trace_id, **data}),
                                        indent=2, default=str), encoding="utf-8")
        temporary.replace(target)

    def merge(self, stage, data):
        target = self.path / (stage + ".json")
        current = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
        self.write(stage, {**current, **data})
