import React, { useMemo } from 'react';
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis, Legend } from 'recharts';
import { EquityTooltip } from './EquityTooltip';

export function EquityChartPanel({
  chartRange,
  setChartRange,
  chartData,
  loading,
  backtestResult,
  formatCurrency,
  onRequestBacktest,
}) {
  const annotated = useMemo(
    () =>
      chartData.map((d, i) => ({
        ...d,
        __idx: i,
        __prevLive: i > 0 ? chartData[i - 1].portfolio_value : null,
      })),
    [chartData]
  );

  const showEquityEmpty = chartData.length === 0;

  return (
    <div className="card">
      <h2>Equity curve</h2>
      <div className="chart-toolbar">
        <div className="chart-range">
          {['1M', '3M', '6M', '1Y', 'All'].map((r) => (
            <button
              key={r}
              type="button"
              className={`chart-range-btn ${chartRange === r ? 'active' : ''}`}
              onClick={() => setChartRange(r)}
            >
              {r}
            </button>
          ))}
        </div>
      </div>
      {loading && chartData.length === 0 && !backtestResult ? (
        <div className="loading-placeholder chart-placeholder" style={{ minHeight: 360 }}>
          <div className="skeleton skeleton-chart" />
        </div>
      ) : null}
      {annotated.length > 0 ? (
        <ResponsiveContainer width="100%" height={360}>
          <AreaChart data={annotated} margin={{ top: 12, right: 12, left: 4, bottom: 8 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" vertical={false} />
            <XAxis
              dataKey="timestamp"
              tickFormatter={(ts) =>
                ts ? new Date(ts).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: '2-digit' }) : ''
              }
              stroke="var(--text-secondary)"
              tick={{ fontSize: 11, fill: 'var(--text-secondary)' }}
              tickLine={false}
              axisLine={{ stroke: 'var(--border)' }}
            />
            <YAxis
              tickFormatter={(v) => (v != null ? `$${(v / 1000).toFixed(0)}k` : '')}
              stroke="var(--text-secondary)"
              tick={{ fontSize: 11, fill: 'var(--text-secondary)', fontFamily: 'var(--font-mono)' }}
              tickLine={false}
              axisLine={{ stroke: 'var(--border)' }}
              width={56}
            />
            <Tooltip
              content={<EquityTooltip formatCurrency={formatCurrency} />}
              cursor={{ stroke: 'rgba(130, 160, 195, 0.45)', strokeWidth: 1 }}
            />
            <Legend wrapperStyle={{ fontSize: 12 }} />
            <Area
              type="monotone"
              dataKey="portfolio_value"
              name="Live"
              stroke="var(--chart-line-live)"
              strokeWidth={1.5}
              fill="var(--chart-fill-live)"
              connectNulls={false}
              dot={false}
              activeDot={{ r: 3, strokeWidth: 1, fill: 'var(--surface-card)', stroke: 'var(--chart-line-live)' }}
            />
            <Area
              type="monotone"
              dataKey="backtest_value"
              name="Backtest"
              stroke="var(--chart-line-bt)"
              strokeWidth={1.5}
              strokeDasharray="4 4"
              fill="var(--chart-fill-bt)"
              connectNulls={false}
              dot={false}
              activeDot={{ r: 3, strokeWidth: 1, fill: 'var(--surface-card)', stroke: 'var(--chart-line-bt)' }}
            />
          </AreaChart>
        </ResponsiveContainer>
      ) : null}
      {showEquityEmpty ? (
        <div className="empty-state chart-placeholder" style={{ minHeight: 320 }}>
          <p>No backtest data yet. Run your first backtest to see strategy performance and compare live vs historical.</p>
          <button type="button" className="empty-state-cta" onClick={onRequestBacktest}>
            Run your first backtest →
          </button>
        </div>
      ) : null}
    </div>
  );
}
