"""Direct Responses client; credentials stay in the selected local provider row."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import ssl
import sys
import time
import tomllib
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parent
DEFAULT_PROFILE = ROOT / "runtime/model.local.json"
MAX_RESPONSE_BYTES = 2_000_000
MAX_LINE_BYTES = 500_000


class ModelError(RuntimeError):
    """Only safe, locally authored error messages may cross this boundary."""


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def endpoint(base_url: str) -> tuple:
    if not isinstance(base_url, str):
        raise ModelError("Base URL must be a string")
    parsed = urlsplit(base_url)
    loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if (parsed.scheme not in ({"https", "http"} if loopback else {"https"})
            or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment):
        raise ModelError("Base URL must use HTTPS without credentials, query or fragment")
    try:
        port = parsed.port
    except ValueError:
        raise ModelError("Invalid endpoint port") from None
    # The configured Codex base is a Responses base, not a Chat Completions base.
    path = parsed.path.rstrip("/")
    if not path.endswith("/responses"):
        path += "/responses"
    return parsed.scheme, parsed.hostname, port, path


def selected_row(database: Path, *, name=None, provider_id=None, app_type="codex") -> dict:
    if not database.is_file():
        raise ModelError("CC Switch database is missing")
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            if provider_id is None:
                # Identify one provider before reading its settings; never enumerate credentials.
                rows = db.execute("SELECT id,name,app_type FROM providers "
                                  "WHERE name=? COLLATE NOCASE AND app_type=?", (name, app_type)).fetchall()
                if len(rows) != 1:
                    raise ModelError("Selected provider is missing or ambiguous")
                provider_id = rows[0]["id"]
            row = db.execute("SELECT id,name,app_type,settings_config FROM providers "
                             "WHERE id=? AND app_type=?", (provider_id, app_type)).fetchone()
            if row is None:
                raise ModelError("Selected provider is missing")
            return dict(row)
    except sqlite3.Error:
        raise ModelError("Cannot read the selected CC Switch provider") from None


def provider_settings(row: dict) -> tuple[dict, str]:
    try:
        settings = json.loads(row["settings_config"])
        config = tomllib.loads(settings["config"])
        provider = config["model_provider"]
        wire = config["model_providers"][provider]
        if wire.get("wire_api") != "responses":
            raise ModelError("Selected provider does not use Responses")
        info = {"base_url": wire["base_url"].rstrip("/"), "model": config["model"],
                "reasoning_effort": config.get("model_reasoning_effort", "medium"),
                "model_provider": provider}
        # OAuth/token fields are deliberately not used, even if the copied row contains them.
        key = settings.get("auth", {}).get("OPENAI_API_KEY")
        if not isinstance(key, str) or not key.strip() or key == "PROXY_MANAGED":
            raise ModelError("Selected provider has no usable API key; OAuth is not supported")
        return info, key
    except (KeyError, TypeError, ValueError):
        raise ModelError("Invalid selected provider configuration") from None


def configure_ccswitch(name: str, database: Path, destination: Path) -> dict:
    row = selected_row(database, name=name)
    info, _ = provider_settings(row)
    endpoint(info["base_url"])
    profile = {"schema_version": 1, "protocol": "openai_responses", **info,
               "timeout_seconds": 180,
               "credential": {"kind": "cc_switch", "database": str(database.resolve()),
                              "provider_id": row["id"], "app_type": row["app_type"],
                              "provider_name": row["name"]}}
    validate_profile(profile)
    if destination.suffixes[-2:] != [".local", ".json"]:
        raise ModelError("Local profile filename must end in .local.json")
    write_json(destination, profile)
    return profile


def validate_profile(profile: dict):
    if (not isinstance(profile, dict) or profile.get("schema_version") != 1
            or profile.get("protocol") != "openai_responses"):
        raise ModelError("Unsupported model profile")
    endpoint(profile.get("base_url"))
    if not isinstance(profile.get("model"), str) or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,160}", profile["model"]):
        raise ModelError("Invalid model ID")
    if profile.get("reasoning_effort") not in {"none", "minimal", "low", "medium", "high", "xhigh"}:
        raise ModelError("Invalid reasoning effort")
    timeout = profile.get("timeout_seconds", 180)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 5 <= timeout <= 300:
        raise ModelError("Timeout must be between 5 and 300 seconds")
    if not isinstance(profile.get("credential"), dict):
        raise ModelError("Missing local credential reference")


def credentials(profile: dict) -> str:
    ref = profile["credential"]
    if ref.get("kind") == "cc_switch":
        row = selected_row(Path(ref["database"]), provider_id=ref["provider_id"], app_type=ref["app_type"])
        info, key = provider_settings(row)
        if (row["name"] != ref["provider_name"]
                or any(info[k] != profile.get(k) for k in ("base_url", "model", "model_provider"))):
            raise ModelError("Selected CC Switch provider changed; reconfigure the local profile")
    elif ref.get("kind") == "environment":
        var = ref.get("variable", "")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", var):
            raise ModelError("Invalid credential environment variable name")
        key = os.environ.get(var)
        if not key:
            raise ModelError("Credential environment variable is empty")
    else:
        raise ModelError("Unsupported credential reference")
    if any(c in key for c in "\r\n"):
        raise ModelError("Invalid API credential")
    return key


def public_config(profile: dict) -> dict:
    ref = profile["credential"]
    return {"provider": ref.get("provider_name", "environment"), "base_url": profile["base_url"],
            "protocol": profile["protocol"], "model": profile["model"],
            "reasoning_effort": profile["reasoning_effort"], "credential_source": ref["kind"]}


def model_available():
    try:
        profile = read_json(DEFAULT_PROFILE)
        validate_profile(profile)
        credentials(profile)
    except (OSError, ValueError, TypeError, ModelError):
        return False
    return True


def response_text(response: dict) -> str:
    if not isinstance(response, dict) or response.get("status") != "completed":
        raise ModelError("Response did not complete; no answer accepted")
    pieces = []
    output = response.get("output")
    if not isinstance(output, list):
        raise ModelError("Response has no output list")
    for item in output:
        if not isinstance(item, dict):
            raise ModelError("Invalid response output")
        if item.get("type") == "reasoning":
            continue
        if item.get("type") != "message":
            raise ModelError("Model returned an unsupported tool/action output")
        for content in item.get("content", []):
            if content.get("type") == "refusal":
                raise ModelError("Model declined the request")
            if content.get("type") == "output_text" and isinstance(content.get("text"), str):
                pieces.append(content["text"])
    result = "".join(pieces)
    if not result.strip():
        raise ModelError("Response completed without answer text")
    return result


class ResponsesClient:
    def __init__(self, profile: Path = DEFAULT_PROFILE):
        try:
            self.profile = read_json(profile)
            validate_profile(self.profile)
        except (OSError, ValueError, TypeError):
            raise ModelError("Cannot load a valid local model profile") from None

    def public(self) -> dict:
        return public_config(self.profile)

    def complete(self, instructions: str, text: str, *, max_output_tokens=6000, output_schema=None) -> dict:
        if not 64 <= max_output_tokens <= 16000 or len(instructions) + len(text) > 100000:
            raise ModelError("Model request exceeds configured bounds")
        key = credentials(self.profile)
        scheme, host, port, path = endpoint(self.profile["base_url"])
        started = time.monotonic()
        deadline = started + self.profile.get("timeout_seconds", 180)
        connection = (http.client.HTTPSConnection(host, port, timeout=30, context=ssl.create_default_context())
                      if scheme == "https" else http.client.HTTPConnection(host, port, timeout=30))
        payload = {"model": self.profile["model"], "instructions": instructions,
                   "input": [{"role": "user", "content": [{"type": "input_text", "text": text}]}],
                   "reasoning": {"effort": self.profile["reasoning_effort"]},
                   "stream": True, "store": False, "max_output_tokens": max_output_tokens}
        if output_schema is not None:
            payload["text"] = {"format": {"type": "json_schema", "name": "project_evidence",
                                          "strict": True, "schema": output_schema}}
        try:
            connection.request("POST", path, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                               {"Authorization": "Bearer " + key, "Content-Type": "application/json",
                                "Accept": "text/event-stream, application/json", "User-Agent": "ai-knowledge/1"})
            transport = connection.sock

            def remaining():
                seconds = deadline - time.monotonic()
                if seconds <= 0:
                    raise ModelError("Model request timed out")
                if transport is not None:
                    transport.settimeout(min(seconds, 30))

            remaining()
            with connection.getresponse() as raw:
                if raw.status != 200:
                    # Never follow redirects or expose untrusted server bodies/headers.
                    raise ModelError(f"Model endpoint returned HTTP {raw.status}; response body withheld")
                content_type = raw.getheader("Content-Type", "").split(";", 1)[0].lower()
                if content_type == "text/event-stream":
                    response = self._stream(raw, remaining)
                elif content_type == "application/json":
                    remaining()
                    data = raw.read(MAX_RESPONSE_BYTES + 1)
                    if len(data) > MAX_RESPONSE_BYTES:
                        raise ModelError("Model response exceeds byte budget")
                    response = json.loads(data)
                else:
                    raise ModelError("Model endpoint returned an unsupported content type")
            answer = response_text(response)
            # A key is never part of the prompt, but also redact an unexpected server echo.
            answer = answer.replace(key, "[REDACTED]")
            usage = response.get("usage", {})
            safe_usage = {k: v for k, v in usage.items()
                          if k in {"input_tokens", "output_tokens", "total_tokens"} and type(v) is int}
            for k in ("input_tokens_details", "output_tokens_details"):
                if isinstance(usage.get(k), dict):
                    safe_usage[k] = {n: v for n, v in usage[k].items()
                                     if n in {"cached_tokens", "reasoning_tokens"} and type(v) is int}
            reported = response.get("model", "unknown")
            if (not isinstance(reported, str) or key in reported
                    or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,160}", reported)):
                reported = "unrecognized"
            return {"text": answer, "requested_model": self.profile["model"], "reported_model": reported,
                    "usage": safe_usage, "elapsed_seconds": round(time.monotonic() - started, 3)}
        except ModelError:
            raise
        except (TimeoutError, socket.timeout):
            raise ModelError("Model request timed out") from None
        except (OSError, http.client.HTTPException):
            raise ModelError("Model transport failed; sensitive details withheld") from None
        except (ValueError, TypeError, KeyError, AttributeError):
            raise ModelError("Malformed model response; sensitive details withheld") from None
        finally:
            connection.close()

    @staticmethod
    def _stream(raw, remaining):
        consumed, event_bytes, event = 0, 0, []
        while True:
            remaining()
            line = raw.readline(MAX_LINE_BYTES + 1)
            consumed += len(line)
            event_bytes += len(line)
            if consumed > MAX_RESPONSE_BYTES or event_bytes > MAX_LINE_BYTES:
                raise ModelError("Model stream exceeds byte budget")
            if not line:
                raise ModelError("Model stream ended before response.completed")
            line = line.decode("utf-8").rstrip("\r\n")
            if line:
                if line.startswith("data:"):
                    event.append(line[5:].lstrip(" "))
                continue
            event_bytes = 0
            if not event:
                continue
            data, event = "\n".join(event), []
            if data == "[DONE]":
                raise ModelError("Model stream ended without a completed response")
            payload = json.loads(data)
            kind = payload.get("type")
            if kind in {"error", "response.failed", "response.incomplete"}:
                raise ModelError("Model response failed or is incomplete; no answer accepted")
            if kind == "response.completed":
                return payload["response"]


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Direct model connection (no source upload in probe)")
    parser.add_argument("--profile", type=Path, default=DEFAULT_PROFILE)
    sub = parser.add_subparsers(dest="command", required=True)
    configure = sub.add_parser("configure-ccswitch")
    configure.add_argument("--provider", required=True)
    configure.add_argument("--database", type=Path, default=Path.home() / ".cc-switch/cc-switch.db")
    sub.add_parser("check")
    sub.add_parser("probe")
    args = parser.parse_args()
    try:
        if args.command == "configure-ccswitch":
            config = configure_ccswitch(args.provider, args.database, args.profile)
            result = {"status": "configured", **public_config(config), "api_key_saved": False}
        else:
            client = ResponsesClient(args.profile)
            credentials(client.profile)
            result = {"status": "configuration_valid", **client.public()}
            if args.command == "probe":
                reply = client.complete("Reply with exactly CONNECTED. No tools or explanation.",
                                        "Synthetic connectivity test. Reply CONNECTED.", max_output_tokens=1024)
                if reply["text"].strip() != "CONNECTED":
                    raise ModelError("Connectivity response did not match the synthetic challenge")
                result.update(status="connected", source_documents_sent=False,
                              checked_at=datetime.now(timezone.utc).isoformat(), **reply)
                write_json(ROOT / "state/model_probe.json", result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ModelError, OSError, KeyError, TypeError, ValueError) as exc:
        message = str(exc) if isinstance(exc, ModelError) else "Local configuration error; sensitive details withheld"
        print(json.dumps({"status": "failed", "error": message}, ensure_ascii=False))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
