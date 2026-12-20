import {
  AssistantChatResponse,
  AuthUser,
  ExpressionEvaluation,
  KnowledgeNode,
  LangGraphResumePayload,
  LangGraphRunResponse,
  LangGraphStartPayload,
  MicroLesson,
  Question,
  RadarSkill,
  RagAskResponse,
  ReflectionItem,
  RevisionPlan,
  StrategyExperiment,
  StudyMaterial,
  StudyTask,
  TokenResponse,
  UserProfile,
} from '../types';

const TOKEN_STORAGE_KEY = 'limitless_token';
const API_BASE =
  (import.meta.env.VITE_API_URL
    ? String(import.meta.env.VITE_API_URL).replace(/\/$/, '')
    : '') + '/api/v1';

let unauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

async function request<T>(
  endpoint: string,
  options: RequestInit & { skipAuthRedirect?: boolean } = {}
): Promise<T> {
  const { skipAuthRedirect, ...fetchOptions } = options;
  const url = `${API_BASE}${endpoint}`;
  const isFormData =
    typeof FormData !== 'undefined' && fetchOptions.body instanceof FormData;
  const token = getStoredToken();

  const headers = new Headers(fetchOptions.headers || {});
  if (!isFormData && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  const res = await fetch(url, { ...fetchOptions, headers });
  if (res.status === 401 && !skipAuthRedirect && unauthorizedHandler) {
    unauthorizedHandler();
  }

  if (!res.ok) {
    const errData = await res.json().catch(() => ({}));
    const detail =
      typeof errData?.detail === 'string'
        ? errData.detail
        : Array.isArray(errData?.detail)
          ? errData.detail.map((item: { msg?: string }) => item.msg || '').join('; ')
          : '';
    throw new Error(detail || `HTTP Error ${res.status}`);
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

interface BackendSkill {
  id: string;
  subject: string;
  title: string;
  description: string;
  difficulty: string;
  estimated_minutes: number;
  prerequisites: string[];
}

interface BackendQuestion {
  id: string;
  skill_id: string;
  prompt: string;
  options: Array<{ id: string; text: string }>;
  concept_tested?: string;
  difficulty?: string;
  question_type?: string;
}

interface BackendTask {
  id: string;
  user_id: string;
  skill_id: string | null;
  title: string;
  duration_minutes: number;
  goal_label: string;
  status: 'pending' | 'completed' | 'missed' | 'rescheduled';
  scheduled_date: string;
  barrier_reason: string | null;
  adjustment_suggested: string | null;
  created_at: string;
}

interface BackendStrategyEfficacy {
  strategy_type: string;
  avg_retention: number;
  trials_completed: number;
  success_rate: number;
  recommended: boolean;
}

interface BackendAnalyticsOverview {
  total_interactions: number;
  overall_accuracy: number;
  avg_mastery: number;
  skills_mastered: number;
  skills_developing: number;
  active_gaps: number;
  unassessed_skills: number;
  strategy_efficacy: BackendStrategyEfficacy[];
}

const STRATEGY_CATALOG: Array<{ id: string; name: string; description: string }> = [
  {
    id: 'worked_example',
    name: 'Worked Example',
    description: 'Concrete step-by-step traces and boundary counter-examples.',
  },
  {
    id: 'visual_diagram',
    name: 'Visual Diagram',
    description: 'Spatial tree intervals, recursion call stacks, and memory graphs.',
  },
  {
    id: 'active_practice',
    name: 'Active Practice',
    description: 'Targeted drills with progressive feedback and mastery checks.',
  },
  {
    id: 'structured_text',
    name: 'Structured Text',
    description: 'Concise invariant proofs and structured algorithmic definitions.',
  },
];

function mapBackendTask(t: BackendTask): StudyTask {
  return {
    id: t.id,
    title: t.title,
    duration_minutes: t.duration_minutes,
    skill_id: t.skill_id,
    goal_id: t.goal_label,
    goal_label: t.goal_label,
    status: t.status,
    scheduled_date: t.scheduled_date,
    barrier_reason: t.barrier_reason ?? undefined,
    adjustment_suggested: t.adjustment_suggested ?? undefined,
    created_at: t.created_at,
  };
}

function mapQuestion(q: BackendQuestion): Question {
  return {
    id: q.id,
    skill_id: q.skill_id,
    topic_id: q.skill_id,
    prompt: q.prompt,
    options: q.options,
    concept_tested: q.concept_tested,
    difficulty: q.difficulty,
    question_type: q.question_type,
  };
}

function buildMicroLessonFromExplanation(
  concept: string,
  exp: {
    title: string;
    format_used: string;
    core_intuition: string;
    tailored_walkthrough: string;
    common_trap_warning: string;
    quick_check_question: string;
  }
): MicroLesson {
  const richContent = [
    `Core Intuition:\n${exp.core_intuition}`,
    `Walkthrough (${exp.format_used.replace('_', ' ')}):\n${exp.tailored_walkthrough}`,
    `Common Trap:\n${exp.common_trap_warning}`,
    `Quick Check:\n${exp.quick_check_question}`,
  ].join('\n\n');

  return {
    title: exp.title,
    concept,
    formats: {
      worked_example: { label: 'Worked Example', content: richContent },
      visual_diagram: { label: 'Visual Diagram', content: richContent },
      structured_text: { label: 'Structured Text', content: richContent },
      active_practice: { label: 'Active Practice', content: richContent },
    },
  };
}

export const api = {
  // --- Auth Endpoints ---
  register: (payload: { email: string; password: string; full_name: string }) =>
    request<AuthUser>('/auth/register', {
      method: 'POST',
      body: JSON.stringify(payload),
      skipAuthRedirect: true,
    }),

  login: (payload: { email: string; password: string }) =>
    request<TokenResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify(payload),
      skipAuthRedirect: true,
    }),

  getMe: () => request<AuthUser>('/auth/me'),

  // --- Health ---
  getHealth: async () => {
    const res = await request<{
      status: string;
      platform: string;
      environment: string;
      database_connected: boolean;
      llm_configured: boolean;
    }>('/health', { skipAuthRedirect: true });
    return {
      status: res.status,
      platform: res.platform,
      api_key_configured: res.llm_configured,
      mode: res.llm_configured ? 'live_gemini' : 'deterministic_demo',
    };
  },

  // --- Profile & Onboarding ---
  getProfile: async (): Promise<UserProfile> => {
    const [me, prof] = await Promise.all([
      request<AuthUser>('/auth/me'),
      request<{
        id: string;
        user_id: string;
        current_study: string | null;
        goals: string[];
        comfortable_subjects: string[];
        hard_topics: string[];
        stuck_reaction: string | null;
        difficulty_type: UserProfile['difficulty_type'] | null;
        preferred_format: string | null;
        daily_study_hours: number;
        schedule_preference: string;
        planning_barriers: string[];
        academic_baseline: UserProfile['academic_baseline'];
        current_cycle_stage: number;
      }>('/profile'),
    ]);
    return {
      id: prof.id,
      user_id: me.id,
      name: me.full_name,
      email: me.email,
      current_study: prof.current_study || 'Student',
      goals: prof.goals || [],
      comfortable_subjects: prof.comfortable_subjects || [],
      hard_topics: prof.hard_topics || [],
      stuck_reaction: prof.stuck_reaction ?? undefined,
      difficulty_type: prof.difficulty_type ?? undefined,
      preferred_format: prof.preferred_format ?? undefined,
      daily_study_hours: prof.daily_study_hours,
      schedule_preference: prof.schedule_preference,
      planning_barriers: prof.planning_barriers || [],
      academic_baseline: prof.academic_baseline,
      current_cycle_stage: prof.current_cycle_stage,
    };
  },

  saveOnboarding: async (data: Partial<UserProfile>) => {
    const payload = {
      current_study: data.current_study ?? null,
      goals: data.goals || [],
      comfortable_subjects: data.comfortable_subjects || [],
      hard_topics: data.hard_topics || [],
      stuck_reaction: data.stuck_reaction ?? null,
      difficulty_type: data.difficulty_type ?? null,
      preferred_format: data.preferred_format ?? null,
      daily_study_hours: data.daily_study_hours ?? 1.5,
      schedule_preference: data.schedule_preference === 'fixed' ? 'fixed' : 'flexible',
      planning_barriers: data.planning_barriers || [],
      academic_baseline: data.academic_baseline || {},
    };
    const updated = await request('/profile/onboarding', {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
    return {
      success: true,
      message: 'Onboarding saved to PostgreSQL profile.',
      recommended_first_diagnostic: updated,
    };
  },

  // --- Curriculum, Diagnostics & Learning Path ---
  getSkills: () => request<BackendSkill[]>('/skills'),

  getTopics: () => request<BackendSkill[]>('/skills'),

  getTopicQuestions: async (skillId: string): Promise<Question[]> => {
    const raw = await request<BackendQuestion[]>(`/skills/${encodeURIComponent(skillId)}/questions`);
    return raw.map(mapQuestion);
  },

  generateAdaptiveQuestion: async (payload: {
    skill_id: string;
    target_misconception?: string | null;
    difficulty?: 'easy' | 'medium' | 'hard';
  }): Promise<{ question: Question; mode: string }> => {
    const res = await request<{
      question: BackendQuestion;
      meta: { mode: string };
    }>('/ai/generate-question', {
      method: 'POST',
      body: JSON.stringify({
        skill_id: payload.skill_id,
        target_misconception: payload.target_misconception ?? null,
        difficulty: payload.difficulty || 'medium',
      }),
    });
    return {
      question: mapQuestion(res.question),
      mode: res.meta.mode,
    };
  },

  submitAssessment: async (payload: {
    skill_id: string;
    question_id: string;
    selected_option_id: string;
    confidence_level?: 'low' | 'medium' | 'high';
    time_spent_ms?: number;
  }) => {
    const res = await request<{
      is_correct: boolean;
      selected_option_id: string;
      feedback: string;
      diagnosed_misconception: string | null;
      concept_tested: string;
      updated_mastery_score: number;
      new_status: string;
      suggested_next_stage: number;
      mastery_source: string;
    }>('/assessments/submit', {
      method: 'POST',
      body: JSON.stringify({
        skill_id: payload.skill_id,
        question_id: payload.question_id,
        selected_option_id: payload.selected_option_id,
        confidence_level: payload.confidence_level || 'medium',
        time_spent_ms: payload.time_spent_ms ?? 3000,
      }),
    });

    let microLesson: MicroLesson | null = null;
    if (!res.is_correct) {
      try {
        const expRes = await request<{
          explanation: {
            title: string;
            format_used: string;
            core_intuition: string;
            tailored_walkthrough: string;
            common_trap_warning: string;
            quick_check_question: string;
          };
        }>('/ai/explain-misconception', {
          method: 'POST',
          body: JSON.stringify({
            skill_id: payload.skill_id,
            misconception: res.diagnosed_misconception,
          }),
        });
        microLesson = buildMicroLessonFromExplanation(res.concept_tested, expRes.explanation);
      } catch {
        microLesson = null;
      }
    }

    return {
      is_correct: res.is_correct,
      selected_option: res.selected_option_id,
      feedback: res.feedback,
      diagnosed_misconception: res.diagnosed_misconception,
      concept_tested: res.concept_tested,
      updated_mastery_score: res.updated_mastery_score,
      new_status: res.new_status,
      mastery_source: res.mastery_source,
      explanation: res.feedback,
      micro_lesson: microLesson,
      suggested_next_stage: res.suggested_next_stage,
    };
  },

  getLearningPath: async () => {
    const [pathRes, skills] = await Promise.all([
      request<{
        current_cycle_stage: number;
        stages: Array<{ stage: number; name: string; desc: string; completed: boolean; active: boolean }>;
        skill_states: Array<{
          skill_id: string;
          mastery_score: number;
          evidence_count: number;
          status: KnowledgeNode['status'];
          last_assessed_at: string | null;
        }>;
      }>('/learning-path'),
      request<BackendSkill[]>('/skills'),
    ]);

    const stateById = new Map(pathRes.skill_states.map((s) => [s.skill_id, s]));
    const nodes: KnowledgeNode[] = skills.map((skill) => {
      const state = stateById.get(skill.id);
      return {
        id: skill.id,
        subject: skill.subject,
        title: skill.title,
        description: skill.description,
        prerequisites: skill.prerequisites || [],
        mastery_score: state ? state.mastery_score : 0,
        evidence_count: state ? state.evidence_count : 0,
        status: state ? state.status : 'unassessed',
        last_assessed: state?.last_assessed_at ?? undefined,
      };
    });

    const priorityNode =
      nodes.find((n) => n.status === 'gap_detected') ||
      nodes.find((n) => n.status === 'unassessed') ||
      nodes[0];

    return {
      current_stage: pathRes.current_cycle_stage,
      stages: pathRes.stages,
      nodes,
      immediate_focus: {
        title: priorityNode ? `Focus: ${priorityNode.title}` : 'Review Learning Cycle',
        why: priorityNode
          ? priorityNode.description
          : 'Continue building verified mastery.',
        estimated_time: '20 min',
        action_type: 'diagnostic',
      },
    };
  },

  // --- Strategy Experiments ---
  getStrategyExperiments: async (): Promise<{ summary: string; strategies: StrategyExperiment[] }> => {
    const overview = await request<BackendAnalyticsOverview>('/analytics/overview');
    const byType = new Map(
      overview.strategy_efficacy.map((item) => [item.strategy_type, item])
    );

    const strategies: StrategyExperiment[] = STRATEGY_CATALOG.map((item) => {
      const stats = byType.get(item.id);
      return {
        id: item.id,
        name: item.name,
        description: item.description,
        observed_retention: stats ? stats.avg_retention : 0,
        trials_completed: stats ? stats.trials_completed : 0,
        recommended: stats ? stats.recommended : false,
      };
    });

    const best = [...strategies]
      .filter((s) => s.trials_completed > 0)
      .sort((a, b) => b.observed_retention - a.observed_retention)[0];

    return {
      summary: best
        ? `Empirical evidence favors ${best.name} (${best.observed_retention.toFixed(1)}% retention across ${best.trials_completed} trial(s)).`
        : 'Complete mini-trials below to calibrate which learning format maximizes your retention.',
      strategies,
    };
  },

  recordStrategyExperiment: (payload: {
    skill_id: string;
    strategy_type: string;
    retention_score: number;
    clarity_rating: number;
    followup_correct: boolean;
    notes?: string;
  }) =>
    request('/strategy-experiments', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // --- Planner & Tasks ---
  getTasks: async (): Promise<StudyTask[]> => {
    const raw = await request<BackendTask[]>('/tasks');
    return raw.map(mapBackendTask);
  },

  createTask: async (payload: {
    title: string;
    duration_minutes: number;
    skill_id?: string | null;
    goal_label?: string;
    scheduled_date?: string;
  }): Promise<StudyTask> => {
    const raw = await request<BackendTask>('/tasks', {
      method: 'POST',
      body: JSON.stringify({
        title: payload.title,
        duration_minutes: payload.duration_minutes,
        skill_id: payload.skill_id ?? null,
        goal_label: payload.goal_label || 'General',
        scheduled_date: payload.scheduled_date || 'Today',
      }),
    });
    return mapBackendTask(raw);
  },

  updateTask: async (
    taskId: string,
    payload: { status?: string; title?: string; duration_minutes?: number }
  ): Promise<StudyTask> => {
    const raw = await request<BackendTask>(`/tasks/${encodeURIComponent(taskId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
    return mapBackendTask(raw);
  },

  recordTaskBarrier: async (taskId: string, barrier_reason: string) => {
    const raw = await request<BackendTask>(`/tasks/${encodeURIComponent(taskId)}/barrier`, {
      method: 'POST',
      body: JSON.stringify({ barrier_reason }),
    });
    return {
      success: true,
      adjustment_suggested: raw.adjustment_suggested || 'Task rescheduled supportively.',
      task: mapBackendTask(raw),
    };
  },

  // --- Expression Studio ---
  evaluateExpression: async (payload: {
    skill_id?: string;
    concept?: string;
    explanation: string;
    style?: 'interview' | 'exam' | 'simple' | 'peer';
  }): Promise<ExpressionEvaluation> => {
    const normalizedStyle =
      payload.style === 'peer' ? 'simple' : payload.style || 'interview';
    const res = await request<{
      evaluation: ExpressionEvaluation;
      meta: { mode: string; model: string };
    }>('/ai/evaluate-expression', {
      method: 'POST',
      body: JSON.stringify({
        skill_id: payload.skill_id ?? null,
        concept: payload.concept ?? null,
        explanation: payload.explanation,
        style: normalizedStyle,
      }),
    });
    return {
      ...res.evaluation,
      mode: res.meta.mode,
    };
  },

  // --- Skill Gap Radar ---
  getSkillsRadar: () =>
    request<{ target_profile: string; skills: RadarSkill[] }>('/analytics/radar'),

  // --- Reflections ---
  getReflections: async (): Promise<ReflectionItem[]> => {
    const raw = await request<
      Array<{
        id: string;
        what_understood: string;
        what_helped: string;
        best_approach: string;
        next_step: string;
        created_at: string;
      }>
    >('/reflections');
    return raw.map((r) => ({
      id: r.id,
      what_understood: r.what_understood,
      what_helped: r.what_helped,
      best_approach: r.best_approach,
      next_step: r.next_step,
      timestamp: r.created_at,
    }));
  },

  saveReflection: (payload: {
    what_understood: string;
    what_helped: string;
    best_approach: string;
    next_step: string;
  }) =>
    request('/reflections', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // --- Analytics Overview ---
  getAnalytics: async () => {
    const [overview, radar] = await Promise.all([
      request<BackendAnalyticsOverview>('/analytics/overview'),
      request<{ target_profile: string; skills: RadarSkill[] }>('/analytics/radar'),
    ]);

    return {
      stats: {
        concepts_mastered: overview.skills_mastered,
        concepts_developing: overview.skills_developing,
        active_gaps: overview.active_gaps,
        learning_velocity: `${overview.overall_accuracy.toFixed(0)}% Acc (${overview.total_interactions} tries)`,
      },
      mastery_progression: [
        { date: 'Baseline', current: 45, baseline: 45 },
        { date: 'Assessed Avg', current: Math.round(overview.avg_mastery), baseline: 45 },
        { date: 'Target', current: 80, baseline: 45 },
      ],
      domain_competence: radar.skills.map((s) => ({
        domain: s.subject,
        score: s.assessed ? s.demonstrated : 0,
        benchmark: s.required,
      })),
      strategy_efficacy: overview.strategy_efficacy.map((s) => ({
        name: s.strategy_type.replace('_', ' '),
        retention: s.avg_retention,
      })),
      raw: overview,
    };
  },

  // --- DKT + Ebbinghaus Revision Plan ---
  getRevisionPlan: () => request<RevisionPlan>('/learning-path/revisions'),

  // --- RAG Study Vault ---
  listMaterials: () => request<StudyMaterial[]>('/rag/materials'),

  uploadMaterial: (file: File, skillId?: string) => {
    const formData = new FormData();
    formData.append('file', file);
    if (skillId && skillId.trim()) {
      formData.append('skill_id', skillId.trim());
    }
    return request<StudyMaterial>('/rag/materials/upload', {
      method: 'POST',
      body: formData,
    });
  },

  askStudyMaterials: (payload: {
    question: string;
    top_k?: number;
    min_score?: number;
    material_id?: string | null;
  }) =>
    request<RagAskResponse>('/rag/ask', {
      method: 'POST',
      body: JSON.stringify({
        question: payload.question,
        top_k: payload.top_k ?? 4,
        min_score: payload.min_score ?? 0.25,
        material_id: payload.material_id || null,
      }),
    }),

  // --- Manual Tool-Calling Assistant ---
  assistantChat: (payload: { message: string; max_iterations?: number }) =>
    request<AssistantChatResponse>('/assistant/chat', {
      method: 'POST',
      body: JSON.stringify({
        message: payload.message,
        max_iterations: payload.max_iterations ?? 5,
      }),
    }),

  // --- LangGraph HITL Coaching ---
  startLangGraphCoach: (payload: LangGraphStartPayload) =>
    request<LangGraphRunResponse>('/workflows/langgraph/start', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  getLangGraphCoachState: (threadId: string) =>
    request<LangGraphRunResponse>(
      `/workflows/langgraph/${encodeURIComponent(threadId)}`
    ),

  resumeLangGraphCoach: (threadId: string, payload: LangGraphResumePayload) =>
    request<LangGraphRunResponse>(
      `/workflows/langgraph/${encodeURIComponent(threadId)}/resume`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),
};
