export type JsonObject = Record<string, unknown>;
export type GenerationLanguage = 'zh-CN' | 'en-US';
export const defaultRecordedSkillStrategy = 'replay';

export interface SceneManifest {
  schemaVersion: '0.1';
  scene: string;
  title: string;
  description: string;
}

export type CatalogOrigin = 'builtin' | 'user';

export interface SceneCatalogReadyItem extends SceneManifest {
  status: 'ready';
  origins: CatalogOrigin[];
  writable: boolean;
  sceneRoots: string[];
}

export interface SceneCatalogErrorItem {
  status: 'error';
  scene: string;
  title: string;
  description: string;
  origins: CatalogOrigin[];
  writable: false;
  sceneRoots: string[];
  error: string;
}

export type SceneCatalogItem = SceneCatalogReadyItem | SceneCatalogErrorItem;

export interface TaskInputDefinition {
  type: 'string';
  label: string;
  description?: string | null;
  default: string;
}

export interface TaskSource {
  tracePath: string;
  processedLogPath: string;
  conversionCommand: string;
  recordingPreparationCommand?: string | null;
  traceGenerationCommand?: string | null;
  stepBindings?: Record<string, number | number[] | null>;
}

export interface TaskManifest {
  schemaVersion: '0.2';
  scene: string;
  task: string;
  title: string;
  description: string;
  goal: string;
  source: TaskSource;
  inputs: Record<string, TaskInputDefinition>;
}

export interface CuaSkillManifest {
  schemaVersion: '0.1';
  kind: 'cua-skill';
  skillName: string;
  taskSchemaVersion: '0.3';
}

export interface SkillTaskManifest {
  schemaVersion: '0.3';
  skillName: string;
  title: string;
  description: string;
  goal: string;
  source: TaskSource;
  inputs: Record<string, TaskInputDefinition>;
}

export type TaskAssetManifest = TaskManifest | SkillTaskManifest;

export interface SkillDescription {
  skillName: string;
  description: string;
  goal: string;
  inputs: Record<string, TaskInputDefinition>;
  taskCount: number;
  actionCount: number;
}

export type SkillCatalogItem =
  | (SkillDescription & { status: 'ready' })
  | { status: 'error'; skillName: string; description: string; error: string };

export interface TaskDescription extends TaskManifest {
  origin: CatalogOrigin;
  writable: boolean;
  taskRoot: string;
  taskYamlPath: string;
  taskCount: number;
  actionCount: number;
}

export interface TaskCatalogReadyItem extends TaskDescription {
  status: 'ready';
}

export interface TaskCatalogErrorItem {
  status: 'error';
  scene: string;
  task: string;
  title: string;
  error: string;
  origins: CatalogOrigin[];
  taskRoots: string[];
}

export type TaskCatalogItem = TaskCatalogReadyItem | TaskCatalogErrorItem;

export interface ExecutorResult {
  schemaVersion: '0.2';
  status: 'succeeded' | 'failed';
  sourceYamlPath: string;
  dryRun: boolean;
  taskCount?: number | null;
  midsceneResult?: Record<string, unknown> | null;
  fallback?: {
    triggered: true;
    from: 'replay';
    to: 'adaptive';
    completedSteps: string[];
    failedStep: string;
    pendingSteps: string[];
    uncertainSteps: string[];
    recoveryStatus: 'succeeded' | 'failed';
  };
  reportPath?: string | null;
  finalScreenshotPath?: string | null;
  finishedAt: string;
  error?: string | null;
}

export interface NativeAiActExecutorResult {
  schemaVersion: '0.1';
  status: 'succeeded' | 'failed';
  sourcePromptPath: string;
  dryRun: boolean;
  midsceneResult?: string | null;
  reportPath?: string | null;
  finalScreenshotPath?: string | null;
  finishedAt: string;
  error?: string | null;
}

export type TraceOperationType = 'click' | 'doubleClick' | 'rightClick' | 'input' | 'keyboard' | 'wait' | 'aiAct';

export interface ShowuiTraceOperation {
  type: TraceOperationType;
  prompt?: string | null;
  locatePrompt?: string | null;
  value?: string | null;
  key?: string | null;
  condition?: string | null;
  useReferenceImage?: boolean;
}

export interface ShowuiTraceStep {
  step_idx: number;
  caption: {
    operation: ShowuiTraceOperation;
    [key: string]: unknown;
  };
  [key: string]: unknown;
}

export interface ShowuiTrace {
  trajectory: ShowuiTraceStep[];
  [key: string]: unknown;
}

export interface ProcessedLogStep {
  timestamp: number;
  start_timestamp?: number;
  end_timestamp?: number;
  screenshot_timestamp?: number;
  scroll_end_timestamp?: number;
  action?: string;
  clipboard_text?: string;
  screenshot_reference?: string;
  [key: string]: unknown;
}

export interface TaskCatalogRoots {
  builtinProjectsRoot?: string;
  userProjectsRoot?: string;
}

export interface DataPaths {
  root: string;
  projectsRoot: string;
  runsRoot: string;
  cacheRoot: string;
}

export interface RuntimeLayout {
  catalog: TaskCatalogRoots;
  data?: DataPaths;
  skillsRoot?: string;
}

export interface TaskPaths {
  origin: 'builtin' | 'user';
  writable: boolean;
  sceneRoot: string;
  taskRoot: string;
  sceneManifestPath: string;
  taskManifestPath: string;
  taskYamlPath: string;
}

export interface ResolvedTaskResult {
  document: JsonObject;
  manifest: TaskAssetManifest;
  sourcePath: string;
  inputs: Record<string, string>;
  origin: 'builtin' | 'user';
  writable: boolean;
}
