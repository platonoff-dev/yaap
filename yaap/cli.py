import argparse
import asyncio
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .server import serve


class Client:
    def __init__(self, state, *, local=False):
        root = Path(state)
        self.url = (not local and os.environ.get("YAAP_URL")) or (root / "url").read_text().strip()
        self.token = (not local and os.environ.get("YAAP_TOKEN")) or (
            root / "token"
        ).read_text().strip()

    def open(self, path, body=None, timeout=60, **query):
        url = (
            self.url
            + "/"
            + path
            + "?"
            + urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
        )
        req = urllib.request.Request(
            url,
            json.dumps(body).encode() if body is not None else None,
            {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
        )
        return urllib.request.urlopen(req, timeout=timeout)

    def call(self, path, body=None, **query):
        with self.open(path, body, **query) as response:
            return json.load(response)


def export_timeline(client, run, destination):
    with client.open("stream", run=run) as response:
        events = [json.loads(line) for line in response]
    if not events:
        raise ValueError("no events for that run")
    data = json.dumps(events, ensure_ascii=True).replace("<", r"\u003c")
    template = Path(__file__).with_name("timeline.html").read_text()
    with open(
        destination, "x", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)
    ) as out:
        out.write(template.replace("__EVENTS__", data))


def main():
    parser = argparse.ArgumentParser(prog="yaap")
    parser.add_argument("--state", default=os.environ.get("YAAP_STATE", ".yaap"))
    commands = parser.add_subparsers(dest="action", required=True)
    server = commands.add_parser("serve")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8040)
    server.add_argument("--driver", choices=("local", "k3s"), default="local")
    server.add_argument("--repo", type=Path)
    server.add_argument("--providers")
    server.add_argument("--timeout", type=int, default=300)
    server.add_argument("--namespace", default="yaap-workers")
    server.add_argument("--image", default="python:3.12-bookworm")
    server.add_argument("--runtime-class")
    run = commands.add_parser("run")
    run.add_argument("prompt")
    run.add_argument("--name", default="head")
    run.add_argument("--provider", default="mock")
    run.add_argument("--program", default="echo")
    run.add_argument("--target-run")
    spawn = commands.add_parser("spawn")
    spawn.add_argument("parent")
    spawn.add_argument("prompt")
    spawn.add_argument("--placement", choices=("new_pod", "same_pod"), default="new_pod")
    spawn.add_argument("--revision")
    spawn.add_argument("--name", default="helper")
    spawn.add_argument("--provider", default="mock")
    spawn.add_argument("--program", default="echo")
    commands.add_parser("permissions")
    decide = commands.add_parser("decide")
    decide.add_argument("id")
    decide.add_argument("decision", choices=("allow_once", "cancel"))
    commands.add_parser("remove").add_argument("agent")
    commands.add_parser("agents").add_argument("--run")
    commands.add_parser("runs").add_argument("--failed", action="store_true")
    for name, key in (("reply", "wait"), ("chat", "agent"), ("resume", "agent"), ("retire", "run")):
        cmd = commands.add_parser(name)
        cmd.add_argument(key)
        if name != "retire":
            cmd.add_argument("text")
    timeline = commands.add_parser("timeline")
    timeline.add_argument("run")
    timeline.add_argument("destination", type=Path)
    stream = commands.add_parser("trace")
    stream.add_argument("--run")
    stream.add_argument("--agent")
    stream.add_argument("--kind")
    stream.add_argument("--after", type=int, default=0)
    stream.add_argument("--search", dest="q")
    stream.add_argument("--follow", action="store_true")
    args = parser.parse_args()
    try:
        if args.action == "serve":
            asyncio.run(serve(args))
            return
        client = Client(args.state)
        body = vars(args).copy()
        action = body.pop("action")
        body.pop("state")
        if action == "timeline":
            export_timeline(client, args.run, args.destination)
            return
        if action == "trace":
            body["follow"] = int(body["follow"])
            with client.open("stream", **body, timeout=None) as response:
                for line in response:
                    print(line.decode().rstrip(), flush=True)
            return
        if action == "runs":
            body["failed"] = int(body["failed"])
        result = (
            client.call(action, **body)
            if action in ("agents", "runs", "permissions")
            else client.call("runs" if action == "run" else action, body)
        )
        print(json.dumps(result, indent=2))
    except urllib.error.HTTPError as exc:
        sys.exit(exc.read().decode())
    except (ValueError, FileExistsError) as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
