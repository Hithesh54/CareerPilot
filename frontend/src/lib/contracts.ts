/**
 * Shapes shared by the private dashboard and the public demo.
 * They mirror the response models of the private API. Keep personal values out of this file.
 */

export type Eligibility = "eligible" | "needs_review" | "ineligible";
export type Recommendation = "draft" | "review" | "archive" | "not_eligible" | "unscored";
export type ApplicationStatus =
  | "not_started"
  | "queued"
  | "draft_ready"
  | "reviewed"
  | "rejected"
  | "confirmation_pending"
  | "submitted";
/** The statuses a person may choose. */
export type NextStatus = "draft_ready" | "reviewed" | "rejected" | "submitted";
export type PackageState = "none" | "queued" | "ready" | "blocked" | "failed";
export type LocationTier = "preferred" | "remote" | "other" | "unknown";

export interface JobSummary {
  id: number;
  applicationId: number | null;
  title: string;
  employer: string;
  location: string;
  locationTier: LocationTier;
  roleFamilies: string[];
  score: number | null;
  eligibility: Eligibility | null;
  recommendation: Recommendation;
  status: ApplicationStatus;
  packageState: PackageState;
  flagCount: number;
  firstSeenAt: string;
  closed: boolean;
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  pageSize: number;
}

export interface DocumentLink {
  kind: "resume" | "cover_letter";
  format: "pdf" | "docx";
}

export interface PackagePreview {
  letter: string[];
  wordCount: number;
  problems: string[];
  checkByEye: string[];
  documents: DocumentLink[];
  createdAt: string;
  outdated: boolean;
}

export interface JobDetail extends JobSummary {
  description: string;
  jobUrl: string | null;
  explanation: string;
  /** Each value runs from 0 to 1. Null means it was left out of the score. */
  scoreParts: { key: string; weight: number; value: number | null }[];
  checks: { requirement: string; result: "met" | "not_met" | "unknown"; note: string }[];
  matchedSkills: { skill: string; evidence: string[] }[];
  missingSkills: string[];
  flags: string[];
  package: PackagePreview | null;
  submittedAt: string | null;
  confirmation: string | null;
}

export interface Count {
  key: string;
  count: number;
}

export interface Metrics {
  total: number;
  toReview: number;
  packagesReady: number;
  submitted: number;
  averageScore: number | null;
  byStatus: Count[];
  byFamily: Count[];
  scoreBands: Count[];
}

export interface JobFilters {
  view: "review" | "all";
  search: string;
  status: ApplicationStatus | "";
  family: string;
  tier: LocationTier | "";
  sort: "score" | "newest" | "employer";
  page: number;
}

/** Everything the shared dashboard needs. Each app supplies its own version. */
export interface DashboardProvider {
  listJobs(filters: JobFilters): Promise<Page<JobSummary>>;
  getJob(id: number): Promise<JobDetail>;
  getMetrics(): Promise<Metrics>;
  generatePreview(jobId: number): Promise<JobDetail>;
  updateStatus(applicationId: number, status: NextStatus, confirmation?: string): Promise<JobDetail>;
  /** Left out where files cannot be downloaded. */
  documentUrl?(applicationId: number, document: DocumentLink): string;
  /** Left out where a job has no page of its own. */
  detailUrl?(applicationId: number): string;
  /** Shown above every package, for example to say that it is a sample. */
  packageNote?: string;
  /** Shown at the top of every open job. */
  notice?: string;
  /** Demo only. */
  resetDemo?(): Promise<void>;
}
