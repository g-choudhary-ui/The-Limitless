export interface AuthUser {
  id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  created_at?: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
}

export interface UserProfile {
  id: string;
  user_id?: string;
  name: string;
  email?: string;
  current_study: string;
  goals: string[];
  comfortable_subjects: string[];
  hard_topics: string[];
  stuck_reaction?: string;
  difficulty_type?: 'understanding' | 'remembering' | 'application' | 'explanation';
  preferred_format?: string;
  daily_study_hours: number;
  schedule_preference: string;
  planning_barriers: string[];
  academic_baseline?: {
    recent_gpa?: string;
    target_role?: string;
    upcoming_deadlines?: string;
  };
  current_cycle_stage: number; // 1 to 6
}

export interface KnowledgeNode {
  id: string;
  subject: string;
  title: string;
  description: string;
  prerequisites: string[];
  mastery_score: number;
  evidence_count: number;
  status: 'unassessed' | 'developing' | 'mastered' | 'gap_detected';
  last_assessed?: string;
}

export interface QuestionOption {
  id: string;
  text: string;
  is_correct?: boolean;
  misconception?: string | null;
  feedback?: string;
}

export interface Question {
  id: string;
  skill_id?: string;
  topic_id: string;
  prompt: string;
  options: QuestionOption[];
  concept_tested?: string;
  difficulty?: string;
  question_type?: string;
}

export interface MicroLessonFormat {
  label: string;
  content: string;
}

export interface MicroLesson {
  title: string;
  concept: string;
  formats: Record<string, MicroLessonFormat>;
}

export interface StudyTask {
  id: string;
  title: string;
  duration_minutes: number;
  skill_id?: string | null;
  goal_id?: string;
  goal_label?: string;
  status: 'pending' | 'completed' | 'missed' | 'rescheduled';
  scheduled_date?: string;
  barrier_reason?: string;
  adjustment_suggested?: string;
  created_at?: string;
}

export interface StrategyExperiment {
  id: string;
  name: string;
  description: string;
  observed_retention: number;
  trials_completed: number;
  recommended: boolean;
}

export interface ExpressionEvaluation {
  conceptual_score: number;
  clarity_score: number;
  structure_score: number;
  diagnosis: 'conceptual_gap' | 'expression_difficulty' | 'sound_understanding';
  diagnosis_explanation: string;
  strengths: string[];
  missing_key_points: string[];
  refined_version: string;
  recommended_exercise: string;
  mode?: string;
}

export interface RadarSkill {
  subject: string;
  demonstrated: number;
  required: number;
  assessed: boolean;
  evidence_status: string;
}

export interface ReflectionItem {
  id: string;
  what_understood: string;
  what_helped: string;
  best_approach: string;
  next_step: string;
  timestamp: string;
}

export interface RevisionRecommendation {
  skill_id: string;
  title: string;
  status: string;
  dkt_mastery_score: number;
  effective_retention: number;
  days_since_last_practice: number;
  priority: 'high' | 'medium' | 'low';
  recommended_format: string;
  reason: string;
}

export interface RevisionPlan {
  mastery_source: 'dkt_lstm' | 'heuristic';
  best_strategy_format: string;
  recommendations: RevisionRecommendation[];
}

export interface StudyMaterial {
  id: string;
  user_id: string;
  skill_id?: string | null;
  filename: string;
  content_type: string;
  chunk_count: number;
  created_at: string;
}

export interface RagCitation {
  chunk_id: string;
  material_id: string;
  filename: string;
  page_number: number;
  score: number;
  excerpt: string;
}

export interface AIMeta {
  mode: 'live_gemini' | 'deterministic_fallback';
  model: string;
  latency_ms: number;
  total_tokens?: number | null;
}

export interface RagAskResponse {
  answer: string;
  found_in_context: boolean;
  confidence: 'high' | 'medium' | 'low' | 'insufficient_context' | string;
  citations: RagCitation[];
  meta: AIMeta;
}

export interface ToolCallTrace {
  iteration: number;
  tool_name: string;
  args: Record<string, unknown>;
  success: boolean;
  error?: string | null;
  data?: unknown;
}

export interface AssistantChatResponse {
  answer: string;
  source: 'gemini_tools' | 'deterministic_fallback';
  iterations_used: number;
  tool_trace: ToolCallTrace[];
}

export interface LangGraphStartPayload {
  target_skill_id?: string | null;
  goal_label?: string;
  auto_schedule?: boolean;
  include_practice_question?: boolean;
  mastery_threshold?: number;
  require_approval?: boolean;
}

export interface LangGraphResumePayload {
  approved: boolean;
  custom_task_title?: string | null;
  custom_duration_minutes?: number | null;
}

export interface LangGraphRunResponse {
  thread_id: string;
  status: 'paused' | 'completed';
  next_nodes: string[];
  interrupt_payload: {
    question?: string;
    skill_id?: string;
    recommended_format?: string;
    proposed_duration_minutes?: number;
    [key: string]: unknown;
  } | null;
  state: Record<string, unknown>;
}
