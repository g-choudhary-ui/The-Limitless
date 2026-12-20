import React, { useEffect, useId, useState } from 'react';
import {
  Bot,
  BrainCircuit,
  CheckCircle2,
  Clock,
  GitBranch,
  Play,
  RefreshCw,
  Send,
  ShieldCheck,
  Sparkles,
  Wrench,
  XCircle,
} from 'lucide-react';
import { useApp } from '../context/AppContext';
import { api } from '../services/api';
import {
  AssistantChatResponse,
  LangGraphRunResponse,
  RevisionPlan,
} from '../types';

const WORKFLOW_STEPS = [
  { id: 'diagnose_profile', label: 'Diagnose Profile' },
  { id: 'investigate_misconception', label: 'Investigate + RAG' },
  { id: 'generate_intervention', label: 'Generate Intervention' },
  { id: 'approval_gate', label: 'HITL Gate' },
  { id: 'plan_next_step', label: 'Plan Next Step' },
];

export const CoachStudioPage: React.FC = () => {
  const { showToast } = useApp();

  // Section A: DKT + Ebbinghaus Revision Queue
  const [revisionPlan, setRevisionPlan] = useState<RevisionPlan | null>(null);
  const [loadingRevisions, setLoadingRevisions] = useState<boolean>(true);
  const [skills, setSkills] = useState<Array<{ id: string; title: string }>>([]);

  // Section B: LangGraph HITL Coaching Panel
  const [targetSkillId, setTargetSkillId] = useState<string>('');
  const [requireApproval, setRequireApproval] = useState<boolean>(true);
  const [includeQuestion, setIncludeQuestion] = useState<boolean>(true);
  const [runningGraph, setRunningGraph] = useState<boolean>(false);
  const [graphRun, setGraphRun] = useState<LangGraphRunResponse | null>(null);
  const [customTaskTitle, setCustomTaskTitle] = useState<string>('');
  const [customDuration, setCustomDuration] = useState<number>(25);

  // Section C: Tool-Calling Assistant Chat
  const [chatMessage, setChatMessage] = useState<string>(
    'Check my weakest skill and schedule a 25-minute practice task'
  );
  const [chatLoading, setChatLoading] = useState<boolean>(false);
  const [chatResponse, setChatResponse] = useState<AssistantChatResponse | null>(null);

  const skillSelectId = useId();
  const customTitleId = useId();
  const customDurId = useId();
  const chatInputId = useId();

  const loadInitialData = async () => {
    setLoadingRevisions(true);
    try {
      const [plan, skillList] = await Promise.all([
        api.getRevisionPlan(),
        api.getSkills(),
      ]);
      setRevisionPlan(plan);
      setSkills(skillList.map((s) => ({ id: s.id, title: s.title })));
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : 'Failed to load DKT revision queue.',
        'warning'
      );
    } finally {
      setLoadingRevisions(false);
    }
  };

  useEffect(() => {
    loadInitialData();
  }, []);

  const triggerLangGraph = async (explicitSkillId?: string) => {
    setRunningGraph(true);
    const skillOverride = explicitSkillId !== undefined ? explicitSkillId : targetSkillId;
    try {
      const run = await api.startLangGraphCoach({
        target_skill_id: skillOverride || null,
        goal_label: 'Targeted Mastery',
        auto_schedule: true,
        include_practice_question: includeQuestion,
        mastery_threshold: 0.8,
        require_approval: requireApproval,
      });
      setGraphRun(run);
      const skillTitle =
        (run.state.diagnosed_skill_title as string | undefined) ||
        (run.state.diagnosed_skill_id as string | undefined) ||
        'Target Skill';
      const formatUsed =
        (run.state.recommended_format as string | undefined) || 'worked_example';
      setCustomTaskTitle(`Review ${skillTitle} (${formatUsed})`);
      setCustomDuration(
        Number(run.interrupt_payload?.proposed_duration_minutes || 25)
      );

      if (run.status === 'paused') {
        showToast('Coaching workflow paused at HITL Approval Gate.', 'info');
      } else {
        showToast('LangGraph coaching run completed!', 'success');
      }
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : 'Failed to start LangGraph workflow.',
        'warning'
      );
    } finally {
      setRunningGraph(false);
    }
  };

  const handleResumeGraph = async (approved: boolean) => {
    if (!graphRun) return;
    setRunningGraph(true);
    try {
      const updated = await api.resumeLangGraphCoach(graphRun.thread_id, {
        approved,
        custom_task_title: approved && customTaskTitle.trim() ? customTaskTitle.trim() : null,
        custom_duration_minutes: approved ? customDuration : null,
      });
      setGraphRun(updated);
      showToast(
        approved
          ? 'Approved! Study task scheduled in PostgreSQL.'
          : 'Task scheduling declined cleanly.',
        approved ? 'success' : 'info'
      );
      await loadInitialData();
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : 'Could not resume LangGraph workflow.',
        'warning'
      );
    } finally {
      setRunningGraph(false);
    }
  };

  const handleRefreshGraphState = async () => {
    if (!graphRun) return;
    try {
      const fresh = await api.getLangGraphCoachState(graphRun.thread_id);
      setGraphRun(fresh);
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : 'Could not fetch checkpoint state.',
        'warning'
      );
    }
  };

  const handleAssistantSend = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!chatMessage.trim()) return;
    setChatLoading(true);
    try {
      const res = await api.assistantChat({
        message: chatMessage.trim(),
        max_iterations: 5,
      });
      setChatResponse(res);
      showToast(
        `Assistant replied via ${res.source} (${res.tool_trace.length} tool call(s)).`,
        'success'
      );
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : 'Assistant request failed.',
        'warning'
      );
    } finally {
      setChatLoading(false);
    }
  };

  const nodeHistory = Array.isArray(graphRun?.state?.node_history)
    ? (graphRun.state.node_history as string[])
    : [];
  const explanationPayload = graphRun?.state?.explanation_payload as
    | {
        explanation?: {
          title?: string;
          core_intuition?: string;
          tailored_walkthrough?: string;
        };
      }
    | undefined;
  const practiceQuestion = graphRun?.state?.practice_question as
    | { question?: { prompt?: string; concept_tested?: string } }
    | undefined;

  return (
    <div className="space-y-8 pb-16 max-w-6xl mx-auto">
      {/* Header */}
      <div>
        <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-brand-50 dark:bg-brand-950/60 text-brand-700 dark:text-brand-300 border border-brand-200 dark:border-brand-900 mb-2">
          <GitBranch className="w-3.5 h-3.5" />
          <span>Phases 4, 5 &amp; 8 — DKT + Tools + LangGraph HITL</span>
        </div>
        <h1 className="font-display font-extrabold text-2xl sm:text-3xl text-[#2e2322] dark:text-[#f7ede6]">
          AI Coach &amp; LangGraph Studio
        </h1>
        <p className="text-xs sm:text-sm text-[#786866] dark:text-[#aa9896] mt-1 max-w-3xl leading-relaxed">
          Inspect real PyTorch DKT + Ebbinghaus revision priorities, steer the multi-step LangGraph workflow with Human-in-the-Loop approval, or chat directly with your tool-calling study assistant.
        </p>
      </div>

      {/* SECTION A: DKT + Ebbinghaus Revision Queue */}
      <section className="glass-card rounded-3xl p-6 border border-beige-200 dark:border-brand-900/50 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-beige-200/80 dark:border-brand-900/40 pb-3">
          <div className="flex items-center gap-2">
            <BrainCircuit className="w-5 h-5 text-brand-600 dark:text-brand-400" />
            <h2 className="font-display font-bold text-base text-[#2e2322] dark:text-[#f7ede6]">
              DKT + Ebbinghaus Revision Queue
            </h2>
          </div>
          {revisionPlan && (
            <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono">
              <span className="px-2.5 py-0.5 rounded-full bg-brand-100 dark:bg-brand-950 text-brand-800 dark:text-brand-200">
                Source: {revisionPlan.mastery_source}
              </span>
              <span className="px-2.5 py-0.5 rounded-full bg-beige-100 dark:bg-[#2b2120] text-[#6e5541] dark:text-[#d3c4be]">
                Top Format: {revisionPlan.best_strategy_format}
              </span>
            </div>
          )}
        </div>

        {loadingRevisions ? (
          <p className="text-xs text-[#786866] dark:text-[#aa9896]">
            Computing DKT mastery &amp; Ebbinghaus decay...
          </p>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {revisionPlan?.recommendations.map((rec) => (
              <div
                key={rec.skill_id}
                className="p-4 rounded-2xl bg-white/80 dark:bg-[#241d1d] border border-beige-200 dark:border-brand-900/50 flex flex-col justify-between gap-3"
              >
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="font-bold text-sm text-[#2e2322] dark:text-[#f7ede6]">
                      {rec.title}
                    </h3>
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-mono font-bold uppercase ${
                        rec.priority === 'high'
                          ? 'bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300'
                          : rec.priority === 'medium'
                            ? 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300'
                            : 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300'
                      }`}
                    >
                      {rec.priority} priority
                    </span>
                  </div>
                  <p className="text-xs text-[#786866] dark:text-[#aa9896] leading-relaxed">
                    {rec.reason}
                  </p>
                  <div className="flex flex-wrap gap-3 text-[11px] font-mono text-[#5a4536] dark:text-[#d3c4be]">
                    <span>DKT: {rec.dkt_mastery_score.toFixed(1)}%</span>
                    <span>Retention: {rec.effective_retention.toFixed(1)}%</span>
                    <span>{rec.days_since_last_practice.toFixed(1)}d ago</span>
                  </div>
                </div>
                <button
                  type="button"
                  disabled={runningGraph}
                  onClick={() => {
                    setTargetSkillId(rec.skill_id);
                    triggerLangGraph(rec.skill_id);
                  }}
                  className="inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-bold text-brand-700 dark:text-brand-200 bg-brand-50 dark:bg-brand-950/60 border border-brand-200 dark:border-brand-800 hover:bg-brand-100 dark:hover:bg-brand-900/60 transition-colors"
                >
                  <Play className="w-3.5 h-3.5" />
                  <span>Coach This Skill</span>
                </button>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* SECTION B & C Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* SECTION B: LangGraph HITL Coaching Panel */}
        <section className="lg:col-span-7 glass-card rounded-3xl p-6 border border-beige-200 dark:border-brand-900/50 space-y-5">
          <div className="flex items-center justify-between border-b border-beige-200/80 dark:border-brand-900/40 pb-3">
            <div className="flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-brand-600 dark:text-brand-400" />
              <h2 className="font-display font-bold text-base text-[#2e2322] dark:text-[#f7ede6]">
                LangGraph HITL Coaching Workflow
              </h2>
            </div>
            {graphRun && (
              <button
                type="button"
                onClick={handleRefreshGraphState}
                className="inline-flex items-center gap-1 text-[11px] font-mono text-brand-700 dark:text-brand-300 hover:underline"
              >
                <RefreshCw className="w-3 h-3" />
                <span>Sync Thread</span>
              </button>
            )}
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              triggerLangGraph();
            }}
            className="space-y-4 p-4 rounded-2xl bg-beige-50 dark:bg-[#241d1d] border border-beige-200 dark:border-brand-900/40"
          >
            <div className="space-y-1.5">
              <label
                htmlFor={skillSelectId}
                className="block text-xs font-semibold text-[#2e2322] dark:text-[#f7ede6]"
              >
                Target Skill
              </label>
              <select
                id={skillSelectId}
                value={targetSkillId}
                onChange={(e) => setTargetSkillId(e.target.value)}
                className="w-full px-3 py-2 rounded-xl border border-beige-300 dark:border-brand-900/60 bg-white dark:bg-[#1f1918] text-xs font-medium text-[#2e2322] dark:text-[#f7ede6]"
              >
                <option value="">Auto-detect Weakest Skill (DKT Priority)</option>
                {skills.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.title}
                  </option>
                ))}
              </select>
            </div>

            <div className="flex flex-wrap gap-4 text-xs text-[#2e2322] dark:text-[#f7ede6]">
              <label className="inline-flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={requireApproval}
                  onChange={(e) => setRequireApproval(e.target.checked)}
                  className="accent-brand-600 rounded"
                />
                <span>Require HITL approval before scheduling task</span>
              </label>
              <label className="inline-flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={includeQuestion}
                  onChange={(e) => setIncludeQuestion(e.target.checked)}
                  className="accent-brand-600 rounded"
                />
                <span>Generate adaptive MCQ</span>
              </label>
            </div>

            <button
              type="submit"
              disabled={runningGraph}
              className="w-full inline-flex items-center justify-center gap-2 py-2.5 px-4 rounded-xl text-xs font-bold text-white bg-gradient-to-r from-brand-600 to-electric-600 hover:from-brand-500 hover:to-electric-500 shadow-sm disabled:opacity-60 transition-all"
            >
              <Play className="w-3.5 h-3.5" />
              <span>{runningGraph ? 'Running Graph...' : 'Run LangGraph Coaching Workflow'}</span>
            </button>
          </form>

          {graphRun && (
            <div className="space-y-4">
              {/* Live Node Stepper */}
              <div className="space-y-2">
                <div className="flex items-center justify-between text-[11px] font-mono text-[#786866] dark:text-[#aa9896]">
                  <span>Thread: {graphRun.thread_id.slice(0, 8)}...</span>
                  <span
                    className={`px-2 py-0.5 rounded-full font-bold uppercase ${
                      graphRun.status === 'paused'
                        ? 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300'
                        : 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300'
                    }`}
                  >
                    {graphRun.status}
                  </span>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
                  {WORKFLOW_STEPS.map((step) => {
                    const done = nodeHistory.includes(step.id);
                    const nextActive = graphRun.next_nodes.includes(step.id);
                    return (
                      <div
                        key={step.id}
                        className={`p-2.5 rounded-xl border text-[11px] font-semibold text-center transition-all ${
                          nextActive
                            ? 'border-amber-500 bg-amber-50 dark:bg-amber-950/40 text-amber-800 dark:text-amber-200 ring-2 ring-amber-400/30'
                            : done
                              ? 'border-emerald-500/40 bg-emerald-50/70 dark:bg-emerald-950/30 text-emerald-800 dark:text-emerald-200'
                              : 'border-beige-200 dark:border-brand-900/40 text-[#786866] dark:text-[#aa9896]'
                        }`}
                      >
                        {step.label}
                      </div>
                    );
                  })}
                </div>
                {nodeHistory.includes('summarize_mastery') && (
                  <p className="text-xs text-emerald-700 dark:text-emerald-300 font-medium">
                    Early-exit branch executed: summarize_mastery
                  </p>
                )}
              </div>

              {/* Diagnosed Intervention Output */}
              <div className="p-4 rounded-2xl bg-white/80 dark:bg-[#241d1d] border border-beige-200 dark:border-brand-900/50 space-y-3 text-xs">
                {Boolean(graphRun.state.misconception_summary) && (
                  <div>
                    <span className="font-bold text-brand-700 dark:text-brand-300">
                      Diagnosed Focus:{' '}
                    </span>
                    <span className="text-[#2e2322] dark:text-[#f7ede6]">
                      {String(graphRun.state.misconception_summary)}
                    </span>
                  </div>
                )}

                {explanationPayload?.explanation?.core_intuition && (
                  <div className="p-3 rounded-xl bg-beige-50 dark:bg-[#1f1918] border border-beige-200 dark:border-brand-900/40 space-y-1">
                    <div className="font-bold text-[#2e2322] dark:text-[#f7ede6]">
                      {explanationPayload.explanation.title || 'Tailored Intervention'}
                    </div>
                    <p className="text-[#5a4536] dark:text-[#d3c4be] leading-relaxed">
                      {explanationPayload.explanation.core_intuition}
                    </p>
                  </div>
                )}

                {practiceQuestion?.question?.prompt && (
                  <div className="p-3 rounded-xl bg-brand-50/60 dark:bg-brand-950/30 border border-brand-200/80 dark:border-brand-900 space-y-1">
                    <div className="font-bold text-brand-800 dark:text-brand-200">
                      Generated Practice Question Saved to DB
                    </div>
                    <p className="text-[#2e2322] dark:text-[#f7ede6]">
                      {practiceQuestion.question.prompt}
                    </p>
                  </div>
                )}

                {Boolean(graphRun.state.final_summary) && (
                  <div className="p-3 rounded-xl bg-emerald-50/70 dark:bg-emerald-950/30 border border-emerald-200 dark:border-emerald-800 text-emerald-900 dark:text-emerald-200">
                    {String(graphRun.state.final_summary)}
                  </div>
                )}
              </div>

              {/* HITL Approval Card */}
              {graphRun.status === 'paused' && (
                <div className="p-5 rounded-2xl bg-amber-50/90 dark:bg-amber-950/30 border border-amber-400/60 space-y-4">
                  <div className="flex items-start gap-2.5">
                    <ShieldCheck className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
                    <div>
                      <h3 className="font-bold text-sm text-amber-900 dark:text-amber-200">
                        Human-in-the-Loop Approval Required
                      </h3>
                      <p className="text-xs text-amber-800 dark:text-amber-300 mt-0.5">
                        {graphRun.interrupt_payload?.question ||
                          'Customize and approve scheduling this study task into your PostgreSQL planner.'}
                      </p>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                    <div className="sm:col-span-2 space-y-1">
                      <label
                        htmlFor={customTitleId}
                        className="block text-[11px] font-semibold text-amber-900 dark:text-amber-200"
                      >
                        Task Title
                      </label>
                      <input
                        id={customTitleId}
                        type="text"
                        value={customTaskTitle}
                        onChange={(e) => setCustomTaskTitle(e.target.value)}
                        className="w-full px-3 py-2 rounded-xl border border-amber-300 dark:border-amber-800 bg-white dark:bg-[#1f1918] text-xs text-[#2e2322] dark:text-[#f7ede6]"
                      />
                    </div>
                    <div className="space-y-1">
                      <label
                        htmlFor={customDurId}
                        className="block text-[11px] font-semibold text-amber-900 dark:text-amber-200"
                      >
                        Duration (min)
                      </label>
                      <input
                        id={customDurId}
                        type="number"
                        min={5}
                        max={480}
                        value={customDuration}
                        onChange={(e) => setCustomDuration(Number(e.target.value) || 25)}
                        className="w-full px-3 py-2 rounded-xl border border-amber-300 dark:border-amber-800 bg-white dark:bg-[#1f1918] text-xs text-[#2e2322] dark:text-[#f7ede6]"
                      />
                    </div>
                  </div>

                  <div className="flex flex-wrap gap-3">
                    <button
                      type="button"
                      disabled={runningGraph}
                      onClick={() => handleResumeGraph(true)}
                      className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-bold text-white bg-emerald-600 hover:bg-emerald-500 disabled:opacity-60"
                    >
                      <CheckCircle2 className="w-4 h-4" />
                      <span>Approve &amp; Schedule</span>
                    </button>
                    <button
                      type="button"
                      disabled={runningGraph}
                      onClick={() => handleResumeGraph(false)}
                      className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-bold text-rose-700 dark:text-rose-200 bg-white dark:bg-[#241d1d] border border-rose-300 dark:border-rose-800 hover:bg-rose-50 disabled:opacity-60"
                    >
                      <XCircle className="w-4 h-4" />
                      <span>Decline Task</span>
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </section>

        {/* SECTION C: Tool-Calling Assistant Chat */}
        <section className="lg:col-span-5 glass-card rounded-3xl p-6 border border-beige-200 dark:border-brand-900/50 space-y-4">
          <div className="flex items-center gap-2 border-b border-beige-200/80 dark:border-brand-900/40 pb-3">
            <Bot className="w-4 h-4 text-brand-600 dark:text-brand-400" />
            <h2 className="font-display font-bold text-base text-[#2e2322] dark:text-[#f7ede6]">
              Tool-Calling Assistant
            </h2>
          </div>

          <form onSubmit={handleAssistantSend} className="space-y-3">
            <label
              htmlFor={chatInputId}
              className="block text-xs font-semibold text-[#2e2322] dark:text-[#f7ede6]"
            >
              Ask your Limitless assistant (multi-turn Gemini tools + offline fallback)
            </label>
            <textarea
              id={chatInputId}
              rows={3}
              value={chatMessage}
              onChange={(e) => setChatMessage(e.target.value)}
              className="w-full px-3.5 py-2.5 rounded-xl border border-beige-300 dark:border-brand-900/60 bg-white dark:bg-[#241d1d] text-xs text-[#2e2322] dark:text-[#f7ede6] outline-none focus:ring-2 focus:ring-brand-500"
            />
            <button
              type="submit"
              disabled={chatLoading}
              className="w-full inline-flex items-center justify-center gap-2 py-2.5 px-4 rounded-xl text-xs font-bold text-white bg-gradient-to-r from-brand-600 to-electric-600 hover:from-brand-500 hover:to-electric-500 shadow-sm disabled:opacity-60"
            >
              <Send className="w-3.5 h-3.5" />
              <span>{chatLoading ? 'Running Tool Loop...' : 'Send to Assistant'}</span>
            </button>
          </form>

          {chatResponse && (
            <div className="space-y-3 pt-2">
              <div className="p-4 rounded-2xl bg-beige-50 dark:bg-[#241d1d] border border-beige-200 dark:border-brand-900/50 space-y-2">
                <div className="flex items-center justify-between text-[11px] font-mono">
                  <span className="px-2 py-0.5 rounded-full bg-brand-100 dark:bg-brand-950 text-brand-800 dark:text-brand-200 font-bold">
                    {chatResponse.source}
                  </span>
                  <span className="text-[#786866] dark:text-[#aa9896] flex items-center gap-1">
                    <Clock className="w-3 h-3" />
                    <span>{chatResponse.iterations_used} step(s)</span>
                  </span>
                </div>
                <p className="text-xs text-[#2e2322] dark:text-[#f7ede6] leading-relaxed whitespace-pre-wrap">
                  {chatResponse.answer}
                </p>
              </div>

              <div className="space-y-2">
                <h3 className="text-[11px] font-bold uppercase tracking-wider text-[#786866] dark:text-[#aa9896] flex items-center gap-1.5">
                  <Wrench className="w-3.5 h-3.5" />
                  <span>Tool Execution Trace ({chatResponse.tool_trace.length})</span>
                </h3>
                {chatResponse.tool_trace.map((trace, idx) => (
                  <details
                    key={`${trace.tool_name}-${idx}`}
                    className="rounded-xl border border-beige-200 dark:border-brand-900/50 bg-white/80 dark:bg-[#241d1d] p-3 text-xs"
                  >
                    <summary className="cursor-pointer font-semibold flex items-center justify-between gap-2 text-[#2e2322] dark:text-[#f7ede6]">
                      <span>
                        #{trace.iteration} {trace.tool_name}
                      </span>
                      <span
                        className={`text-[10px] font-mono px-2 py-0.5 rounded ${
                          trace.success
                            ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300'
                            : 'bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300'
                        }`}
                      >
                        {trace.success ? 'OK' : 'ERROR'}
                      </span>
                    </summary>
                    <div className="mt-2 pt-2 border-t border-beige-200/70 dark:border-brand-900/40 space-y-2">
                      <div className="text-[11px] font-mono text-[#786866] dark:text-[#aa9896]">
                        args: {JSON.stringify(trace.args)}
                      </div>
                      {trace.error ? (
                        <div className="text-[11px] text-rose-600 dark:text-rose-300 font-mono">
                          {trace.error}
                        </div>
                      ) : (
                        <pre
                          tabIndex={0}
                          className="max-h-36 overflow-auto p-2 rounded-lg bg-beige-50 dark:bg-[#1a1515] text-[10px] font-mono text-[#5a4536] dark:text-[#d3c4be]"
                        >
                          <code>{JSON.stringify(trace.data, null, 2)}</code>
                        </pre>
                      )}
                    </div>
                  </details>
                ))}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
};
