import { useEffect, useMemo, useRef, useState } from "react";
import ReactApexChart from "react-apexcharts";
import useSWR from "swr";
import { FrigateStats } from "@/types/stats";
import type { ApexOptions } from "apexcharts";
import { ApexAxisChartSeries } from "@/types/graph";
import { useTranslation } from "react-i18next";
import { useTheme } from "@/context/theme-provider";

type DataPoint = {
  ts: number;
  cpu: number;
  mem: number;
  storageReadMb: number;
};

const MAX_POINTS = 60;
const POLL_MS = 2000;

// System-wide CPU / memory utilisation as reported by the backend
// (psutil.cpu_percent / virtual_memory().percent). Averaging the per-process
// entries is meaningless: per-process CPU can exceed 100% on multi-core hosts
// and per-process memory % does not represent total system usage.
function systemUsage(stats: FrigateStats, key: "cpu" | "mem"): number {
  const v = parseFloat(stats.cpu_usages?.["frigate.full_system"]?.[key] ?? "");
  return isNaN(v) ? 0 : v;
}

function calcStorageIoMb(stats: FrigateStats): number {
  // Use detection fps as a proxy for I/O activity (MB/s estimate)
  // Real I/O metrics aren't in the stats object; use camera fps as indicator
  return stats.detection_fps ?? 0;
}

type SystemStatsLiveChartProps = {
  // stop polling while the parent tab is hidden (tabs stay mounted)
  isActive?: boolean;
};

export default function SystemStatsLiveChart({
  isActive = true,
}: SystemStatsLiveChartProps) {
  const { t } = useTranslation(["views/system"]);
  const { theme, systemTheme } = useTheme();
  const ringBuffer = useRef<DataPoint[]>([]);
  const [points, setPoints] = useState<DataPoint[]>([]);

  const cpuName = t("liveChart.cpu");
  const memName = t("liveChart.memory");
  const fpsName = t("liveChart.detectFps");

  const { data: stats } = useSWR<FrigateStats>("stats", {
    refreshInterval: isActive ? POLL_MS : 0,
    revalidateOnFocus: true,
    dedupingInterval: 1500,
  });

  useEffect(() => {
    if (!stats) return;

    const point: DataPoint = {
      ts: Date.now(),
      cpu: systemUsage(stats, "cpu"),
      mem: systemUsage(stats, "mem"),
      storageReadMb: calcStorageIoMb(stats),
    };

    const buf = ringBuffer.current;
    buf.push(point);
    if (buf.length > MAX_POINTS) {
      buf.splice(0, buf.length - MAX_POINTS);
    }

    setPoints([...buf]);
  }, [stats]);

  const series = useMemo<ApexAxisChartSeries>(
    () => [
      {
        name: cpuName,
        data: points.map((d) => ({
          x: d.ts,
          y: parseFloat(d.cpu.toFixed(1)),
        })),
      },
      {
        name: memName,
        data: points.map((d) => ({
          x: d.ts,
          y: parseFloat(d.mem.toFixed(1)),
        })),
      },
      {
        name: fpsName,
        data: points.map((d) => ({
          x: d.ts,
          y: parseFloat(d.storageReadMb.toFixed(2)),
        })),
      },
    ],
    [points, cpuName, memName, fpsName],
  );

  const options: ApexOptions = {
    chart: {
      type: "line",
      background: "transparent",
      animations: { enabled: false },
      toolbar: { show: false },
      zoom: { enabled: false },
      sparkline: { enabled: false },
    },
    stroke: {
      curve: "smooth",
      width: 2,
    },
    xaxis: {
      type: "datetime",
      // a fixed window, so a handful of early samples is not stretched
      // across a days-long auto range
      range: MAX_POINTS * POLL_MS,
      labels: {
        datetimeUTC: false,
        style: { fontSize: "10px" },
      },
      axisBorder: { show: false },
    },
    yaxis: [
      {
        seriesName: cpuName,
        min: 0,
        max: 100,
        labels: {
          style: { fontSize: "10px" },
          formatter: (v) => `${v.toFixed(0)}%`,
        },
      },
      {
        seriesName: memName,
        min: 0,
        max: 100,
        show: false,
      },
      {
        seriesName: fpsName,
        opposite: true,
        min: 0,
        labels: {
          style: { fontSize: "10px" },
          formatter: (v) => `${v.toFixed(1)}`,
        },
      },
    ],
    legend: {
      position: "top",
      fontSize: "11px",
    },
    tooltip: {
      x: { format: "HH:mm:ss" },
    },
    grid: {
      borderColor: "rgba(128,128,128,0.15)",
    },
    colors: ["#3b82f6", "#22c55e", "#f97316"],
    theme: {
      mode: (systemTheme || theme) === "light" ? "light" : "dark",
    },
  };

  return (
    <div className="mt-4 rounded-lg bg-background_alt p-3 md:rounded-2xl">
      <p className="mb-1 text-sm font-medium">{t("liveChart.title")}</p>
      <p className="mb-3 text-xs text-muted-foreground">
        {t("liveChart.description")}
      </p>
      {points.length < 2 ? (
        <div
          role="status"
          className="flex h-[220px] items-center justify-center text-xs text-muted-foreground"
        >
          {t("liveChart.collecting")}
        </div>
      ) : (
        <ReactApexChart
          type="line"
          height={220}
          series={series}
          options={options}
        />
      )}
    </div>
  );
}
