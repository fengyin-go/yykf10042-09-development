"""业务路由汇总：固定路径的只读汇总先注册，再挂通用资源路由。"""
from __future__ import annotations

from app.routers import handover, resource

ROUTERS = [handover, resource]
