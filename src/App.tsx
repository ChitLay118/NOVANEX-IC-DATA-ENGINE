import { useMemo, useState } from 'react';
import { Check, Copy, Database, ExternalLink, FileJson, Search, ShieldCheck } from 'lucide-react';

interface ManifestDataset {
  index: string;
  records: string;
  csv?: string;
}

interface ManifestData {
  project?: string;
  organization?: string;
  schema_version?: string;
  database_version?: string;
  generated_at?: string;
  distribution?: {
    repository?: string;
    branch?: string;
    raw_base_url?: string;
  };
  datasets?: Record<string, ManifestDataset>;
}

interface SourceStatusItem {
  source_id: string;
  source_name: string;
  source_type: string;
  connector_type: string;
  enabled: boolean;
  last_status: string;
  last_sync: string | null;
  redistribution_allowed: boolean;
}

interface StatisticsData {
  generated_at?: string;
  counts?: Record<string, number>;
  by_memory_type?: Record<string, number>;
  by_verification_status?: Record<string, number>;
}

interface SyncReportData {
  run_id?: string;
  mode?: string;
  started_at?: string;
  finished_at?: string;
  status?: string;
  sources_processed?: number;
  sources_failed?: number;
  new_records?: number;
  updated_records?: number;
  unchanged_records?: number;
  duplicate_records?: number;
  conflict_records?: number;
}

const exportJsonModules = import.meta.glob('/data/exports/**/*.json', {
  eager: true,
  import: 'default',
}) as Record<string, unknown>;

const reportJsonModules = import.meta.glob('/reports/*.json', {
  eager: true,
  import: 'default',
}) as Record<string, unknown>;

function getExportJson<T>(relativePath: string): T | null {
  const key = `/data/exports/${relativePath}`;
  return (exportJsonModules[key] as T) ?? null;
}

function getReportJson<T>(filename: string): T | null {
  const key = `/reports/${filename}`;
  return (reportJsonModules[key] as T) ?? null;
}

export default function App() {
  const [activeTab, setActiveTab] = useState<'datasets' | 'sources' | 'cli'>('datasets');
  const [sourceQuery, setSourceQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<'ALL' | 'READY' | 'NOT_CONFIGURED'>('ALL');
  const [copiedPath, setCopiedPath] = useState<string | null>(null);

  const manifest = useMemo(() => getExportJson<ManifestData>('metadata/manifest.json'), []);
  const stats = useMemo(() => getExportJson<StatisticsData>('metadata/statistics.json'), []);
  const sourceStatus = useMemo(
    () => getExportJson<{ sources?: SourceStatusItem[] }>('metadata/source-status.json'),
    [],
  );
  const latestSync = useMemo(() => getReportJson<SyncReportData>('latest-sync.json'), []);

  const rawBaseUrl =
    manifest?.distribution?.raw_base_url ??
    'https://raw.githubusercontent.com/NOVANEX/NOVANEX-IC-DATA-ENGINE/main/data/exports';

  const datasetEntries = useMemo(() => {
    const entries = Object.entries(manifest?.datasets ?? {});
    return entries.map(([key, paths]) => {
      const idxData = getExportJson<{ record_count?: number }>(paths.index);
      return {
        key,
        ...paths,
        recordCount: idxData?.record_count ?? 0,
      };
    });
  }, [manifest]);

  const filteredSources = useMemo(() => {
    const items = sourceStatus?.sources ?? [];
    const needle = sourceQuery.trim().toLowerCase();
    return items.filter((item) => {
      const matchesQuery =
        !needle ||
        item.source_id.toLowerCase().includes(needle) ||
        item.source_name.toLowerCase().includes(needle) ||
        item.connector_type.toLowerCase().includes(needle);
      const matchesStatus = statusFilter === 'ALL' || item.last_status === statusFilter;
      return matchesQuery && matchesStatus;
    });
  }, [sourceStatus, sourceQuery, statusFilter]);

  const handleCopy = async (value: string, label: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedPath(label);
      setTimeout(() => setCopiedPath(null), 1800);
    } catch {
      setCopiedPath(null);
    }
  };

  const totalICs = stats?.counts?.integrated_circuits ?? 0;
  const totalSmartphones = stats?.counts?.smartphone_devices ?? 0;
  const totalDatasheets = stats?.counts?.datasheets ?? 0;
  const totalConflicts = stats?.counts?.data_conflicts ?? 0;

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-8 px-6 py-4">
          <a href="#top" className="text-lg font-bold tracking-tight text-slate-900 whitespace-nowrap shrink-0">
            NOVANEX IC Data Engine
          </a>

          <nav className="hidden md:flex items-center gap-6 text-sm font-medium text-slate-600">
            <button
              type="button"
              onClick={() => setActiveTab('datasets')}
              className={`hover:text-slate-900 transition-colors whitespace-nowrap shrink-0 ${
                activeTab === 'datasets' ? 'text-slate-900 underline underline-offset-8' : ''
              }`}
            >
              Raw Datasets
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('sources')}
              className={`hover:text-slate-900 transition-colors whitespace-nowrap shrink-0 ${
                activeTab === 'sources' ? 'text-slate-900 underline underline-offset-8' : ''
              }`}
            >
              Source Registry
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('cli')}
              className={`hover:text-slate-900 transition-colors whitespace-nowrap shrink-0 ${
                activeTab === 'cli' ? 'text-slate-900 underline underline-offset-8' : ''
              }`}
            >
              CLI & Workflows
            </button>
          </nav>

          <div className="flex items-center shrink-0">
            <button
              type="button"
              onClick={() => handleCopy(`${rawBaseUrl}/metadata/manifest.json`, 'manifest')}
              className="inline-flex items-center gap-2 rounded-lg bg-slate-900 px-4 py-2 text-xs font-medium text-white hover:bg-slate-800 transition-colors whitespace-nowrap shrink-0"
            >
              {copiedPath === 'manifest' ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              <span>{copiedPath === 'manifest' ? 'Copied Manifest URL' : 'Copy Manifest URL'}</span>
            </button>
          </div>
        </div>
      </header>

      <main id="top" className="mx-auto max-w-6xl px-6 py-10 space-y-10">
        <section className="space-y-4">
          <p className="text-xs font-medium text-slate-500">
            {manifest?.organization ?? 'NOVANEX'} · Schema {manifest?.schema_version ?? '1.0.0'} · Database{' '}
            {manifest?.database_version ?? '1.0.0'}
            {latestSync?.finished_at ? ` · Last Sync ${latestSync.finished_at}` : ''}
          </p>
          <h1 className="max-w-3xl text-3xl font-bold tracking-tight text-slate-900 text-balance">
            Multi-Source Mobile Hardware &amp; Memory IC Publishing Engine
          </h1>
          <p className="max-w-3xl text-base leading-relaxed text-slate-600">
            Automated Python collection, normalization, conflict-preserving validation, and SQLite FTS5 indexing
            pipeline delivering partitioned JSON and CSV datasets through predictable GitHub Raw URLs.
          </p>
        </section>

        <section className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          <div className="rounded-lg border border-slate-200 bg-white p-5">
            <p className="text-xs font-medium text-slate-500">Memory IC Records</p>
            <p className="mt-2 font-mono text-2xl font-semibold text-slate-900 tabular-nums">{totalICs}</p>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white p-5">
            <p className="text-xs font-medium text-slate-500">Smartphone Models</p>
            <p className="mt-2 font-mono text-2xl font-semibold text-slate-900 tabular-nums">{totalSmartphones}</p>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white p-5">
            <p className="text-xs font-medium text-slate-500">Indexed Datasheets</p>
            <p className="mt-2 font-mono text-2xl font-semibold text-slate-900 tabular-nums">{totalDatasheets}</p>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white p-5">
            <p className="text-xs font-medium text-slate-500">Open Data Conflicts</p>
            <p className="mt-2 font-mono text-2xl font-semibold text-slate-900 tabular-nums">{totalConflicts}</p>
          </div>
        </section>

        {activeTab === 'datasets' && (
          <section className="rounded-lg border border-slate-200 bg-white overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-200 px-6 py-4">
              <div>
                <h2 className="text-base font-semibold text-slate-900">Published GitHub Raw Datasets</h2>
                <p className="mt-0.5 text-xs text-slate-500 font-mono">{rawBaseUrl}</p>
              </div>
              <span className="text-xs text-slate-500 font-mono tabular-nums">
                {datasetEntries.length} dataset endpoints
              </span>
            </div>

            {datasetEntries.length === 0 ? (
              <div className="p-8 text-center text-sm text-slate-600">
                No exported manifest found yet. Run <code className="font-mono text-slate-900">python main.py sync</code>{' '}
                to generate <code className="font-mono text-slate-900">data/exports/metadata/manifest.json</code>.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-200 bg-slate-50 text-xs font-medium text-slate-600">
                    <tr>
                      <th className="px-6 py-3">Dataset</th>
                      <th className="px-6 py-3">Index Path</th>
                      <th className="px-6 py-3">Records JSON</th>
                      <th className="px-6 py-3">CSV Export</th>
                      <th className="px-6 py-3 text-right">Records</th>
                      <th className="px-6 py-3 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200">
                    {datasetEntries.map((ds) => {
                      const fullUrl = `${rawBaseUrl}/${ds.records}`;
                      return (
                        <tr key={ds.key} className="hover:bg-slate-50/70">
                          <td className="px-6 py-3 font-medium text-slate-900">{ds.key}</td>
                          <td className="px-6 py-3 font-mono text-xs text-slate-600">{ds.index}</td>
                          <td className="px-6 py-3 font-mono text-xs text-slate-600">{ds.records}</td>
                          <td className="px-6 py-3 font-mono text-xs text-slate-500">{ds.csv ?? '—'}</td>
                          <td className="px-6 py-3 text-right font-mono text-xs text-slate-900 tabular-nums">
                            {ds.recordCount}
                          </td>
                          <td className="px-6 py-3 text-right">
                            <button
                              type="button"
                              onClick={() => handleCopy(fullUrl, ds.key)}
                              className="inline-flex items-center gap-1.5 rounded border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 whitespace-nowrap"
                            >
                              {copiedPath === ds.key ? (
                                <>
                                  <Check className="h-3 w-3" />
                                  <span>Copied</span>
                                </>
                              ) : (
                                <>
                                  <ExternalLink className="h-3 w-3" />
                                  <span>Copy Raw URL</span>
                                </>
                              )}
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        )}

        {activeTab === 'sources' && (
          <section className="rounded-lg border border-slate-200 bg-white overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-200 px-6 py-4">
              <div>
                <h2 className="text-base font-semibold text-slate-900">Configured Source Adapters</h2>
                <p className="mt-0.5 text-xs text-slate-500">
                  Loaded from config/sources.yaml · Disabled or unconfigured sources never halt the pipeline
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-400" />
                  <input
                    type="text"
                    value={sourceQuery}
                    onChange={(e) => setSourceQuery(e.target.value)}
                    placeholder="Filter sources..."
                    className="rounded-md border border-slate-200 bg-white py-1.5 pl-8 pr-3 text-xs text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none"
                  />
                </div>
                <div className="flex items-center gap-1 rounded-md bg-slate-100 p-1">
                  {(['ALL', 'READY', 'NOT_CONFIGURED'] as const).map((status) => (
                    <button
                      key={status}
                      type="button"
                      onClick={() => setStatusFilter(status)}
                      className={`rounded px-2.5 py-1 text-xs font-medium transition-colors whitespace-nowrap shrink-0 ${
                        statusFilter === status
                          ? 'bg-white text-slate-900 shadow-sm'
                          : 'text-slate-600 hover:text-slate-900'
                      }`}
                    >
                      {status === 'ALL' ? 'All' : status}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-slate-200 bg-slate-50 text-xs font-medium text-slate-600">
                  <tr>
                    <th className="px-6 py-3">Source ID</th>
                    <th className="px-6 py-3">Adapter</th>
                    <th className="px-6 py-3">Enabled</th>
                    <th className="px-6 py-3">Status</th>
                    <th className="px-6 py-3">Redistribution</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200">
                  {filteredSources.map((src) => (
                    <tr key={src.source_id} className="hover:bg-slate-50/70">
                      <td className="px-6 py-3">
                        <div className="font-mono text-xs font-medium text-slate-900">{src.source_id}</div>
                        <div className="text-xs text-slate-500">{src.source_name}</div>
                      </td>
                      <td className="px-6 py-3 font-mono text-xs text-slate-600">{src.connector_type}</td>
                      <td className="px-6 py-3 text-xs text-slate-700">{src.enabled ? 'Enabled' : 'Disabled'}</td>
                      <td className="px-6 py-3 font-mono text-xs text-slate-800">{src.last_status}</td>
                      <td className="px-6 py-3 text-xs text-slate-600">
                        {src.redistribution_allowed ? 'Allowed' : 'Metadata / Link Only'}
                      </td>
                    </tr>
                  ))}
                  {filteredSources.length === 0 && (
                    <tr>
                      <td colSpan={5} className="px-6 py-8 text-center text-sm text-slate-500">
                        No sources match your current filter.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {activeTab === 'cli' && (
          <section className="grid gap-6 md:grid-cols-2">
            <div className="rounded-lg border border-slate-200 bg-white p-6 space-y-4">
              <div className="flex items-center gap-2 text-slate-900">
                <Database className="h-4 w-4" />
                <h2 className="text-base font-semibold">Administrative CLI Commands</h2>
              </div>
              <pre className="overflow-x-auto rounded-md bg-slate-900 p-4 text-xs leading-relaxed text-slate-100">
{`python main.py sync
python main.py sync --source github
python main.py sync --source samsung
python main.py sync --type emmc
python main.py full-scan
python main.py import --file input.csv
python main.py validate
python main.py export
python main.py stats
python main.py sources
python main.py health-check`}
              </pre>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-6 space-y-4">
              <div className="flex items-center gap-2 text-slate-900">
                <ShieldCheck className="h-4 w-4" />
                <h2 className="text-base font-semibold">GitHub Actions Automation</h2>
              </div>
              <ul className="space-y-3 text-sm text-slate-600">
                <li className="flex items-start gap-2.5">
                  <FileJson className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" />
                  <span>
                    <strong className="font-medium text-slate-900">daily-sync.yml</strong> — Scheduled daily sync at
                    03:00 UTC with concurrency locks and conditional commits.
                  </span>
                </li>
                <li className="flex items-start gap-2.5">
                  <FileJson className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" />
                  <span>
                    <strong className="font-medium text-slate-900">weekly-full-scan.yml</strong> — Source health scan
                    and datasheet URL verification.
                  </span>
                </li>
                <li className="flex items-start gap-2.5">
                  <FileJson className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" />
                  <span>
                    <strong className="font-medium text-slate-900">manual-import.yml</strong> — Validated maintainer
                    CSV, JSON, and YAML ingestion.
                  </span>
                </li>
                <li className="flex items-start gap-2.5">
                  <FileJson className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" />
                  <span>
                    <strong className="font-medium text-slate-900">validate-and-release.yml</strong> — Runs pytest,
                    SQLite integrity, SHA-256 checksums, and GitHub Releases.
                  </span>
                </li>
              </ul>
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
