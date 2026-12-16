import type { TaskCard } from "../api/types";

type Demo = Pick<TaskCard, "id" | "createdAt" | "task" | "work" | "scores"> &
  Pick<TaskCard, "counts" | "estimate" | "fingerprint"> & {
    agent: keyof typeof AGENTS;
  };

const AGENTS = {
  claude: {
    harness: "claude-code",
    harnessName: "Claude Code",
    model: "claude-opus-5-5",
    modelName: "Opus 5.5",
  },
  codex: {
    harness: "codex",
    harnessName: "Codex",
    model: "gpt-6.2-astra",
    modelName: "GPT-6.2 Astra",
  },
  hermes: {
    harness: "hermes",
    harnessName: "hermes",
    model: "glm-5.4",
    modelName: "GLM-5.4",
  },
} as const;

const DEMOS: Demo[] = [
  {
    id: "tc_4e1f9845f8ca48a5642e4ef8",
    createdAt: "2026-12-14T19:02:11Z",
    task: {
      title: "Add offline sync to a mobile notes app",
      summary:
        "Let notes be edited with no connection and merge cleanly when the device is back online.",
      category: "feature",
      languages: ["TypeScript", "Swift"],
      completed: true,
      acceptanceCriteria: [
        "Notes can be created and edited with no connection",
        "Edits made offline sync when the device reconnects",
        "Two devices editing the same note merge without losing text",
        "A sync that fails is retried without duplicating notes",
        "The app shows which notes haven't synced yet",
      ],
    },
    agent: "claude",
    work: {
      linesAdded: 1840,
      linesRemoved: 312,
      filesTouched: 27,
      commits: 6,
      prompts: 14,
      minutes: 212,
      month: "2026-11",
    },
    scores: {
      frontierScore: 68,
      difficulty: 72,
      specClarity: 64,
      verifiability: 88,
      completeness: 75,
      hours: 25.3,
    },
    counts: { corrections: 5, interruptions: 2, missedBugs: 4 },
    estimate: { lowUsd: 80, highUsd: 280 },
    fingerprint:
      "6b1f0c9d2e4a7b8c5d3e1f0a9b8c7d6e5f4a3b2c1d0e9f8a7b6c5d4e3f2a1b0c",
  },
  {
    id: "tc_3a7e90b1c4d25f6e8a0b1c2d",
    createdAt: "2026-12-12T08:41:55Z",
    task: {
      title: "Prove a rate limiter stays fair under clock skew",
      summary:
        "Show that no client can exceed its share when the servers' clocks drift apart, and check the proof by machine.",
      category: "research",
      languages: ["Lean", "Rust"],
      completed: null,
      acceptanceCriteria: [
        "The proof covers clocks that drift apart by a bounded amount",
        "No client gets more than its share in any window",
        "Every lemma is checked by the proof assistant with no gaps",
        "The model matches the limiter's real refill rule",
      ],
    },
    agent: "codex",
    work: {
      linesAdded: 2960,
      linesRemoved: 410,
      filesTouched: 41,
      commits: 11,
      prompts: 38,
      minutes: 545,
      month: "2026-12",
    },
    scores: {
      frontierScore: 91,
      difficulty: 94,
      specClarity: 78,
      verifiability: 62,
      completeness: 25,
      hours: 113.1,
    },
    counts: { corrections: 21, interruptions: 6, missedBugs: 3 },
    estimate: { lowUsd: 180, highUsd: 640 },
    fingerprint:
      "0d4e8f1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6",
  },
  {
    id: "tc_c81d5e2f90a4b7c6d3e2f1a0",
    createdAt: "2026-12-09T16:20:03Z",
    task: {
      title: "Move a job queue from polling to push delivery",
      summary:
        "Deliver jobs to workers as they arrive instead of on a timer, without losing or repeating any job during the switch.",
      category: "refactor",
      languages: ["Go"],
      completed: true,
      acceptanceCriteria: [
        "Workers receive jobs without polling",
        "No job is delivered twice or lost during the switch",
        "A worker that disconnects gets its unfinished jobs redelivered",
        "Queues can move one at a time with no downtime",
        "Throughput is at least what polling gave",
      ],
    },
    agent: "hermes",
    work: {
      linesAdded: 920,
      linesRemoved: 1105,
      filesTouched: 19,
      commits: 4,
      prompts: 22,
      minutes: 168,
      month: "2026-12",
    },
    scores: {
      frontierScore: 58,
      difficulty: 61,
      specClarity: 82,
      verifiability: 100,
      completeness: 88,
      hours: 8.0,
    },
    counts: { corrections: 12, interruptions: 3, missedBugs: 6 },
    estimate: { lowUsd: 40, highUsd: 150 },
    fingerprint:
      "a1c3e5079b2d4f6081a3c5e7092b4d6f8a1c3e5079b2d4f6081a3c5e7092b4d6",
  },
  {
    id: "tc_5b0f6a7c8d9e1f2a3b4c5d6e",
    createdAt: "2026-12-05T11:07:40Z",
    task: {
      title: "Cut cold-start time of an image-resizing service",
      summary:
        "Bring the first response after a deploy under one second while keeping memory use where it was.",
      category: "infrastructure",
      languages: ["Rust", "TypeScript"],
      completed: true,
      acceptanceCriteria: [
        "Cold start drops below the stated target",
        "Resized images are byte-identical to before",
        "Warm request latency doesn't get worse",
      ],
    },
    agent: "claude",
    work: {
      linesAdded: 640,
      linesRemoved: 288,
      filesTouched: 14,
      commits: 5,
      prompts: 17,
      minutes: 131,
      month: "2026-12",
    },
    scores: {
      frontierScore: 69,
      difficulty: 70,
      specClarity: 55,
      verifiability: 75,
      completeness: 75,
      hours: 8.0,
    },
    counts: { corrections: 7, interruptions: 1, missedBugs: 1 },
    estimate: { lowUsd: 60, highUsd: 210 },
    fingerprint:
      "f09e8d7c6b5a49382716051f4e3d2c1b0a9f8e7d6c5b4a39281706f5e4d3c2b1",
  },
  {
    id: "tc_e4d3c2b1a09f8e7d6c5b4a39",
    createdAt: "2026-11-28T21:33:18Z",
    task: {
      title: "Fix duplicate charges when a payment webhook is retried",
      summary:
        "Make sure a payment event that arrives more than once is only ever applied once.",
      category: "bug fix",
      languages: ["Python", "SQL"],
      completed: true,
      acceptanceCriteria: [
        "A retried webhook never creates a second charge",
        "Retries that arrive out of order are handled",
        "Existing duplicate charges are found and reported",
      ],
    },
    agent: "codex",
    work: {
      linesAdded: 214,
      linesRemoved: 96,
      filesTouched: 9,
      commits: 2,
      prompts: 5,
      minutes: 47,
      month: "2026-11",
    },
    scores: {
      frontierScore: 36,
      difficulty: 38,
      specClarity: 90,
      verifiability: 25,
      completeness: 62,
      hours: 2.0,
    },
    counts: { corrections: 1, interruptions: 0, missedBugs: 0 },
    estimate: { lowUsd: 20, highUsd: 70 },
    fingerprint:
      "7e6d5c4b3a2918070f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a6978",
  },
];

/**
 * Made-up task definitions for the demo: what the mock backend hands out behind a claim link nobody
 * uploaded, and the sample in "how it works". Newest first.
 */
export const DEMO_CARDS: TaskCard[] = DEMOS.map((demo) => ({
  schema: "pittari.task-definition/2",
  ...demo,
  rubric: { version: "2026-12-15", answers: {} },
  agent: AGENTS[demo.agent],
  verified: false,
  reviewedBy: AGENTS[demo.agent].harness,
  cliVersion: "0.2.0",
  url: "https://pittari.com",
}));
