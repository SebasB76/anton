"""Anton as a Hermes plugin: Hermes loads this folder from $HERMES_HOME/plugins/anton (setup.py links it there)."""

from . import finance, hooks, loop, tools, web


def register(ctx):
    tools.register(ctx)
    ctx.register_hook("pre_gateway_dispatch", hooks.dispatch)
    ctx.register_hook("pre_llm_call", hooks.context)
    ctx.register_hook("pre_tool_call", finance.guard)
    ctx.register_platform_handler("whatsapp", hooks.wire)
    if _in_gateway():
        web.start()
        loop.start(ctx)


def _in_gateway() -> bool:
    # `hermes chat` and `hermes cron` load plugins too; the web server and the clock belong to the gateway alone.
    import sys
    return "gateway" in sys.argv[1:3]
