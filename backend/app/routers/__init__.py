"""业务路由汇总：所有模块共用一套资源路由，流水线路由独立注册。"""
from __future__ import annotations

from app.routers import resource, pipeline_routes, oven_routes

# oven 路由带固定前缀 /api/oven，必须先于资源动态路由 /api/{module} 注册，
# 否则 /api/oven/search 会被 /api/{module}/{entry_id} 抢先匹配
ROUTERS = [oven_routes, resource, pipeline_routes]