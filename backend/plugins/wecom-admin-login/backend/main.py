"""WeCom administrator login plugin lifecycle."""

from app.plugins.base import PluginBase


class WeComAdminLoginPlugin(PluginBase):
    """The host resolves this plugin through the login_provider extension."""

    async def on_install(self, ctx) -> None:
        ctx.get_logger().info("WeCom administrator login installed")

    async def on_enable(self, ctx) -> None:
        ctx.get_logger().info("WeCom administrator login enabled")

    async def on_disable(self, ctx) -> None:
        ctx.get_logger().info("WeCom administrator login disabled")

    async def on_uninstall(self, ctx) -> None:
        ctx.get_logger().info("WeCom administrator login uninstalled")
