"""CLI entrypoint for vesida-agent."""

from __future__ import annotations

import argparse
import json
import logging
import signal
import threading
from pathlib import Path

from vesida_agent.agent import VesidaAgent
from vesida_agent.config import AgentConfig
from vesida_agent.web import create_web_server


def _cmd_init_config(args: argparse.Namespace) -> int:
    cfg = AgentConfig()
    out = cfg.save(args.output)
    print(f"Wrote default config to {out}")
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    cfg = AgentConfig.load(args.config)
    agent = VesidaAgent(cfg, config_path=args.config)
    try:
        health = agent.get_health()
        print(json.dumps(health, indent=2, default=str))
    finally:
        agent.shutdown()
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    cfg_path = Path(args.config)
    cfg = AgentConfig.load(cfg_path)
    if not cfg_path.exists():
        cfg.save(cfg_path)

    if args.host:
        cfg.web.host = args.host
    if args.port:
        cfg.web.port = args.port

    agent = VesidaAgent(cfg, config_path=cfg_path)
    agent.start_scheduler_loop()

    if args.mode:
        agent.set_mode(args.mode)

    httpd = create_web_server(agent, host=cfg.web.host, port=cfg.web.port)

    def _stop(signum: int, _frame: object) -> None:
        logging.info("Received signal %d, shutting down...", signum)
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    logging.info(
        "vesida-agent (%s) listening on http://%s:%d (mode=%s, backend=%s)",
        cfg.node_id,
        cfg.web.host,
        cfg.web.port,
        agent.mode,
        cfg.camera.backend,
    )
    try:
        httpd.serve_forever()
    finally:
        agent.shutdown()
        httpd.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(prog="vesida-agent", description="Vesida OpTA node agent")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init-config", help="Write a default YAML config file")
    p_init.add_argument(
        "-o", "--output", default="configs/agent.yaml", help="Destination YAML path"
    )
    p_init.set_defaults(func=_cmd_init_config)

    p_check = sub.add_parser("check", help="Validate config and print node health JSON")
    p_check.add_argument("-c", "--config", default="configs/agent.yaml", help="Config YAML path")
    p_check.set_defaults(func=_cmd_check)

    p_run = sub.add_parser("run", help="Run the agent daemon and config/health web UI")
    p_run.add_argument("-c", "--config", default="configs/agent.yaml", help="Config YAML path")
    p_run.add_argument("--host", default=None, help="Override web bind host")
    p_run.add_argument("--port", type=int, default=None, help="Override web bind port")
    p_run.add_argument(
        "--mode",
        choices=["IDLE", "BENCH", "RUNNING"],
        default=None,
        help="Initial operating mode on startup",
    )
    p_run.set_defaults(func=_cmd_run)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
