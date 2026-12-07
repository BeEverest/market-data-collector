#!/usr/bin/env bash
# 按需构建 ECharts（只含页面实际用到的图表与组件）。
#
# 全量 echarts.min.js 约 1.0MB（gzip 326KB），而页面只用折线/柱状 + 常规组件。
# 本脚本用 esbuild 打成 IIFE 并挂到 window.echarts，产物约 580KB（gzip 193KB）。
# 新增图表类型（如 pie/scatter）时，需在 entry 中补 import 与 echarts.use 后重跑。
#
# 用法：bash docker/build_echarts.sh
set -euo pipefail

BASE="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

cd "$WORK"
npm init -y >/dev/null 2>&1
npm install --silent --no-audit --no-fund echarts@5.6.0 esbuild >/dev/null

cat > entry.js <<'EOF'
import * as echarts from 'echarts/core';
import { LineChart, BarChart } from 'echarts/charts';
import {
  GridComponent, TooltipComponent, LegendComponent, DataZoomComponent,
  MarkLineComponent, MarkAreaComponent, AxisPointerComponent,
  DatasetComponent, TransformComponent, TitleComponent, GraphicComponent,
} from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

echarts.use([
  LineChart, BarChart,
  GridComponent, TooltipComponent, LegendComponent, DataZoomComponent,
  MarkLineComponent, MarkAreaComponent, AxisPointerComponent,
  DatasetComponent, TransformComponent, TitleComponent, GraphicComponent,
  CanvasRenderer,
]);
window.echarts = echarts;
EOF

npx esbuild entry.js --bundle --minify --format=iife --target=es2017 \
  --outfile="$BASE/static/echarts.min.js" >/dev/null

echo "已生成 $BASE/static/echarts.min.js ($(du -h "$BASE/static/echarts.min.js" | cut -f1))"
