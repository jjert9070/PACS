import { useEffect, useRef, useState } from "react";
import {
  ApiClient,
  collectPages,
  query,
  segment,
  SelectiveRepeatWindowQueue,
  seriesPath,
} from "../../shared/api";
import type { DicomSource, Instance, Series, Study } from "../../entities";

export function PaneSourcePicker({
  api,
  study,
  source,
  index,
  onOpen,
}: {
  api: ApiClient;
  study: Study;
  source?: DicomSource;
  index: number;
  onOpen: (series: Series, instance: Instance) => void;
}) {
  const [series, setSeries] = useState<Series[]>([]),
    [selected, setSelected] = useState(source?.series.series_id || ""),
    [instances, setInstances] = useState<Instance[]>([]),
    [tokens, setTokens] = useState([""]),
    [page, setPage] = useState(0),
    [next, setNext] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const identity = JSON.stringify([
    study.study_id,
    study.issuer,
    study.patient_id,
  ]);
  useEffect(() => {
    const controller = new AbortController();
    let live = true;
    setSeries([]);
    setError("");
    setSelected(source?.series.series_id || "");
    setTokens([""]);
    setPage(0);
    collectPages<Series>(async (token) => {
      const data = await api.get<{
        series: Series[];
        next_page_token?: string;
      }>(
        `/studies/${segment(study.study_id)}/series` +
          query({ page_token: token }),
        true,
        controller.signal,
      );
      return { items: data.series, next: data.next_page_token || "" };
    })
      .then((rows) => {
        if (live) setSeries(rows);
      })
      .catch((error) => {
        if (live) setError(error.message);
      });
    return () => {
      live = false;
      controller.abort();
    };
  }, [identity, api]);
  const sourceSeries = source?.series.series_id;
  const previousSourceSeries = useRef(sourceSeries);
  useEffect(() => {
    if (sourceSeries === previousSourceSeries.current) return;
    previousSourceSeries.current = sourceSeries;
    if (sourceSeries && sourceSeries !== selected) {
      setSelected(sourceSeries);
      setTokens([""]);
      setPage(0);
    }
  }, [sourceSeries, selected]);
  useEffect(() => {
    if (!selected) {
      setInstances([]);
      return;
    }
    const controller = new AbortController();
    let live = true;
    setBusy(true);
    setError("");
    setInstances([]);
    setNext("");
    api
      .get<{ instances: Instance[]; next_page_token?: string }>(
        seriesPath(study.study_id, selected) +
          "/instances" +
          query({ page_token: tokens[page] }),
        true,
        controller.signal,
      )
      .then((data) => {
        if (live) {
          setInstances(data.instances);
          setNext(data.next_page_token || "");
        }
      })
      .catch((error) => {
        if (live) setError(error.message);
      })
      .finally(() => {
        if (live) setBusy(false);
      });
    return () => {
      live = false;
      controller.abort();
    };
  }, [identity, selected, page, api]);
  const activeOriginal = source?.series.series_id === selected ? source?.instance : undefined;
  const activeOriginalOutsidePage = activeOriginal &&
    !instances.some((row) => row.sop_uid === activeOriginal.sop_uid);
  return (
    <div
      className="pane-source-picker"
      aria-label={`영상 ${index + 1} 원본 선택`}
    >
      <strong>창 {index + 1}</strong>
      <select
        aria-label={`영상 ${index + 1} 시리즈`}
        value={selected}
        onChange={(e) => {
          setSelected(e.target.value);
          setTokens([""]);
          setPage(0);
        }}
      >
        <option value="">시리즈 선택</option>
        {series.map((row) => (
          <option key={row.series_id} value={row.series_id}>
            {row.modality || "DICOM"} · {row.body_region || "부위 미상"} · …
            {row.series_id.slice(-8)}
          </option>
        ))}
      </select>
      <select
        aria-label={`영상 ${index + 1} 원본`}
        disabled={busy || !selected}
        value={activeOriginal?.sop_uid ?? ""}
        onChange={(e) => {
          const row = instances.find((row) => row.sop_uid === e.target.value),
            s = series.find((row) => row.series_id === selected);
          if (row && s) onOpen(s, row);
        }}
      >
        <option value="">{busy ? "조회 중…" : "원본 선택"}</option>
        {activeOriginalOutsidePage && (
          <option value={activeOriginal.sop_uid}>
            현재 원본 · …{activeOriginal.sop_uid.slice(-8)} · {activeOriginal.frame_count}프레임
          </option>
        )}
        {instances.map((row, i) => (
          <option key={row.sop_uid} value={row.sop_uid}>
            {page * 50 + i + 1} · …{row.sop_uid.slice(-8)} · {row.frame_count}
            프레임
          </option>
        ))}
      </select>
      {page > 0 && (
        <button
          aria-label={`영상 ${index + 1} 이전 원본 페이지`}
          disabled={busy}
          onClick={() => setPage((p) => p - 1)}
        >
          이전
        </button>
      )}
      {next && (
        <button
          aria-label={`영상 ${index + 1} 다음 원본 페이지`}
          disabled={busy}
          onClick={() => {
            setTokens((old) => [...old.slice(0, page + 1), next]);
            setPage((p) => p + 1);
          }}
        >
          다음
        </button>
      )}
      {error && (
        <span className="error" role="alert">
          목록 조회 실패 · {error}
        </span>
      )}
    </div>
  );
}

const thumbnailDownloadWindow = new SelectiveRepeatWindowQueue({
  windowSize: 6,
  minWindowSize: 1,
  maxWindowSize: 16,
  maxRetries: 2,
});
export function SourceThumbnail({
  api,
  study,
  series,
  instance,
}: {
  api: ApiClient;
  study: Study;
  series: Series;
  instance: Instance;
}) {
  const host = useRef<HTMLSpanElement>(null);
  const [image, setImage] = useState("");
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true,
      url = "";
    const controller = new AbortController();
    setImage("");
    setFailed(false);
    if (!host.current || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((e) => e.isIntersecting)) return;
        observer.disconnect();
        void thumbnailDownloadWindow
          .enqueue(async () => {
            if (!live) return null;
            return await api.binary(
              seriesPath(study.study_id, series.series_id) +
                `/instances/${segment(instance.sop_uid)}/frames/0` +
                query({ issuer: study.issuer, patient_id: study.patient_id }),
              undefined,
              controller.signal,
            );
          }, controller.signal)
          .then((result) => {
            if (!live || !result) return;
            url = URL.createObjectURL(result.blob);
            setImage(url);
          })
          .catch((error: unknown) => {
            if (live && (error as Error).name !== "AbortError")
              setFailed(true);
          });
      },
      { root: host.current.closest("aside"), rootMargin: "64px" },
    );
    observer.observe(host.current);
    return () => {
      live = false;
      controller.abort();
      observer.disconnect();
      if (url) URL.revokeObjectURL(url);
    };
  }, [
    api,
    study.study_id,
    study.issuer,
    study.patient_id,
    series.series_id,
    instance.sop_uid,
  ]);
  return (
    <span ref={host} className="source-thumbnail">
      {image && !failed ? (
        <img
          src={image}
          alt={`원본 ${instance.sop_uid} 첫 프레임`}
          onError={() => setFailed(true)}
        />
      ) : (
        <span>{failed ? "미리보기 실패" : "DICOM"}</span>
      )}
    </span>
  );
}
