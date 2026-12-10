"""Shared Gemini transport and credential handling for the local CLI commands."""

from getpass import getpass
import json
import os
import sys
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


MODEL = "gemini-3.1-flash-lite"
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def generate_json(api_key, prompt, fields, *, model=MODEL):
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": {
                "type": "object",
                "properties": fields,
                "required": list(fields),
            },
            "maxOutputTokens": 512,
        },
    }
    if model == "gemini-3.6-flash":
        payload["generationConfig"]["thinkingConfig"] = {"thinkingLevel": "minimal"}
    request = Request(
        ENDPOINT.format(model=model), data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    request.add_unredirected_header("x-goog-api-key", api_key)
    for delay in (1, 2, None):
        try:
            with urlopen(request, timeout=30) as response:
                envelope = json.load(response)
            break
        except HTTPError as exc:
            if exc.code != 503 or delay is None:
                raise
            retry_after = (exc.headers.get("Retry-After") or "").strip() if exc.headers else ""
            if retry_after:
                # A long or unrecognized server wait is better left to a manual rerun.
                if not retry_after.isascii() or not retry_after.isdecimal() or len(retry_after) > 2:
                    raise
                delay = max(delay, int(retry_after))
                if delay > 5:
                    raise
            exc.close()
            reason = "Gemini temporarily unavailable (HTTP 503)"
        except (URLError, TimeoutError, ConnectionError) as exc:
            cause = exc.reason if isinstance(exc, URLError) else exc
            if delay is None or not isinstance(cause, (TimeoutError, ConnectionError)):
                raise
            reason = "Gemini request timed out" if isinstance(cause, TimeoutError) else "Gemini connection interrupted"
        print(f"{reason}. Retrying in {delay}s.", file=sys.stderr)
        sleep(delay)

    try:
        candidate = envelope["candidates"][0]
        if candidate.get("finishReason") != "STOP":
            raise ValueError("Gemini did not finish generating a response.")
        text = "".join(
            part.get("text", "") for part in candidate["content"]["parts"]
            if not part.get("thought")
        )
        result = json.loads(text)
    except (KeyError, IndexError, TypeError, AttributeError, json.JSONDecodeError) as exc:
        raise ValueError("Gemini returned no usable JSON response.") from exc
    if not isinstance(result, dict) or result.keys() != fields.keys():
        raise ValueError("Gemini returned unexpected response fields.")
    return result


def add_key_option(parser):
    parser.add_argument("--prompt-key", action="store_true", help="Enter a free-tier key at a hidden prompt.")


def read_key(parser, prompt_key):
    if prompt_key and not sys.stdin.isatty():
        parser.error("--prompt-key requires an interactive terminal")
    api_key = (getpass("Gemini free-tier key: ") if prompt_key else os.getenv("GEMINI_API_KEY", "")).strip()
    if not api_key:
        parser.error("Set GEMINI_API_KEY from a Free Tier project or use --prompt-key.")
    # Let Google validate the opaque key format. Only screen for invalid header characters.
    if any(not 33 <= ord(character) <= 126 for character in api_key):
        parser.error("The key contains whitespace or non-ASCII characters. Copy it again from Google AI Studio.")
    return api_key


def run_cli(run):
    try:
        print(json.dumps(run(), indent=2))
    except HTTPError as exc:
        hints = {
            400: "Check that the key and model are enabled for your project.",
            401: "Check your API key.",
            403: "Check your API key and project permissions.",
            404: "Check that this model is available to your project.",
            429: "Check the project's free-tier quota before retrying.",
            503: "Gemini is temporarily unavailable. Wait a few minutes and rerun.",
        }
        print(f"Gemini request failed (HTTP {exc.code}). {hints.get(exc.code, 'Try again later.')}", file=sys.stderr)
        return 1
    except (URLError, TimeoutError, ConnectionError):
        print("Could not reach Gemini before the connection failed or timed out.", file=sys.stderr)
        return 1
    except json.JSONDecodeError:
        print("Gemini returned an unreadable response.", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0
