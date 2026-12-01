"""业务路由汇总：通用模块共用一套资源路由，当班代签走独立路由。"""
from __future__ import annotations

from app.routers import proxy, resource

ROUTERS = [proxy, resource]
