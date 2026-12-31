import type { ApplicationStatus, LocationTier, Recommendation } from "@/lib/contracts";

export const STATUS: Record<ApplicationStatus, string> = {
  not_started: "Not started",
  queued: "In progress",
  draft_ready: "Draft ready",
  reviewed: "Reviewed",
  rejected: "Rejected",
  confirmation_pending: "Confirm receipt",
  submitted: "Submitted",
};

export const RECOMMENDATION: Record<Recommendation, string> = {
  draft: "Strong match",
  review: "Worth a look",
  archive: "Low match",
  not_eligible: "Not eligible",
  unscored: "Not scored yet",
};

export const TIER: Record<LocationTier, string> = {
  preferred: "Preferred city",
  remote: "Remote",
  other: "Elsewhere",
  unknown: "Not stated",
};

export const FAMILY: Record<string, string> = {
  security_engineering: "Security engineering",
  soc: "SOC",
  grc: "GRC",
  cloud_security: "Cloud security",
  technology_risk: "Technology risk",
  other: "Other",
};

export const PART: Record<string, string> = {
  technical: "Technical fit",
  experience: "Experience",
  education: "Education",
  interest: "Role interest",
  location: "Location",
  pay: "Pay",
};

export const DOCUMENT = { resume: "Résumé", cover_letter: "Cover letter" };

export function familyName(key: string): string {
  return FAMILY[key] ?? key.replaceAll("_", " ");
}

export function day(value: string): string {
  return new Date(value).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}
