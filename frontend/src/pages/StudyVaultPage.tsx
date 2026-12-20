import React, { useEffect, useId, useState } from 'react';
import {
  BookOpen,
  CheckCircle2,
  Database,
  FileText,
  Filter,
  Search,
  Sparkles,
  UploadCloud,
} from 'lucide-react';
import { useApp } from '../context/AppContext';
import { api } from '../services/api';
import { RagAskResponse, StudyMaterial } from '../types';

const MAX_FILE_BYTES = 10 * 1024 * 1024;

export const StudyVaultPage: React.FC = () => {
  const { showToast } = useApp();

  const [skills, setSkills] = useState<Array<{ id: string; title: string }>>([]);
  const [materials, setMaterials] = useState<StudyMaterial[]>([]);
  const [selectedSkillId, setSelectedSkillId] = useState<string>('');
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState<boolean>(false);
  const [uploadBanner, setUploadBanner] = useState<string | null>(null);

  const [filterMaterialId, setFilterMaterialId] = useState<string | null>(null);
  const [question, setQuestion] = useState<string>('');
  const [asking, setAsking] = useState<boolean>(false);
  const [ragResponse, setRagResponse] = useState<RagAskResponse | null>(null);

  const fileInputId = useId();
  const skillSelectId = useId();
  const questionInputId = useId();

  const refreshVault = async () => {
    try {
      const [skillList, materialList] = await Promise.all([
        api.getSkills(),
        api.listMaterials(),
      ]);
      setSkills(skillList.map((s) => ({ id: s.id, title: s.title })));
      setMaterials(materialList);
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : 'Could not load study materials.',
        'warning'
      );
    }
  };

  useEffect(() => {
    refreshVault();
  }, []);

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0] || null;
    if (!file) {
      setSelectedFile(null);
      return;
    }
    if (file.size > MAX_FILE_BYTES) {
      showToast('File exceeds the 10 MB upload limit.', 'warning');
      e.target.value = '';
      setSelectedFile(null);
      return;
    }
    setSelectedFile(file);
    setUploadBanner(null);
  };

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile) {
      showToast('Choose a .pdf, .md, or .txt note first.', 'info');
      return;
    }
    setUploading(true);
    setUploadBanner(null);
    try {
      const created = await api.uploadMaterial(
        selectedFile,
        selectedSkillId || undefined
      );
      setUploadBanner(
        `Indexed "${created.filename}" into ${created.chunk_count} searchable chunks.`
      );
      setSelectedFile(null);
      showToast(`Indexed ${created.chunk_count} chunks into FAISS + Postgres!`, 'success');
      await refreshVault();
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : 'Failed to upload study material.',
        'warning'
      );
    } finally {
      setUploading(false);
    }
  };

  const handleAsk = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = question.trim();
    if (trimmed.length < 3) {
      showToast('Please enter at least 3 characters for your question.', 'info');
      return;
    }
    setAsking(true);
    try {
      const res = await api.askStudyMaterials({
        question: trimmed,
        top_k: 4,
        min_score: 0.25,
        material_id: filterMaterialId,
      });
      setRagResponse(res);
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : 'Could not query study materials.',
        'warning'
      );
    } finally {
      setAsking(false);
    }
  };

  return (
    <div className="space-y-8 pb-16 max-w-6xl mx-auto">
      {/* Header */}
      <div>
        <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-brand-50 dark:bg-brand-950/60 text-brand-700 dark:text-brand-300 border border-brand-200 dark:border-brand-900 mb-2">
          <Database className="w-3.5 h-3.5" />
          <span>Custom Python RAG + FAISS Vector Vault</span>
        </div>
        <h1 className="font-display font-extrabold text-2xl sm:text-3xl text-[#2e2322] dark:text-[#f7ede6]">
          RAG Study Vault
        </h1>
        <p className="text-xs sm:text-sm text-[#786866] dark:text-[#aa9896] mt-1 max-w-3xl leading-relaxed">
          Upload your lecture PDFs or Markdown notes. Limitless chunks code blocks atomically, embeds them with SentenceTransformers into your user-isolated FAISS index, and answers questions with verified page citations.
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* Left Column: Upload & Materials Library */}
        <div className="lg:col-span-5 space-y-6">
          {/* Upload Panel */}
          <section className="glass-card rounded-3xl p-6 border border-beige-200 dark:border-brand-900/50 space-y-4">
            <div className="flex items-center gap-2 border-b border-beige-200/80 dark:border-brand-900/40 pb-3">
              <UploadCloud className="w-4 h-4 text-brand-600 dark:text-brand-400" />
              <h2 className="font-display font-bold text-sm text-[#2e2322] dark:text-[#f7ede6]">
                Upload Study Notes
              </h2>
            </div>

            <form onSubmit={handleUpload} className="space-y-4">
              <div className="space-y-1.5">
                <label
                  htmlFor={fileInputId}
                  className="block text-xs font-semibold text-[#2e2322] dark:text-[#f7ede6]"
                >
                  Document (.pdf, .md, .txt — max 10 MB)
                </label>
                <input
                  id={fileInputId}
                  type="file"
                  accept=".pdf,.md,.txt"
                  onChange={handleFileChange}
                  className="w-full text-xs text-[#786866] dark:text-[#aa9896] file:mr-3 file:py-2 file:px-3.5 file:rounded-xl file:border-0 file:text-xs file:font-semibold file:bg-brand-100 file:text-brand-800 hover:file:bg-brand-200 dark:file:bg-brand-950 dark:file:text-brand-200"
                />
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor={skillSelectId}
                  className="block text-xs font-semibold text-[#2e2322] dark:text-[#f7ede6]"
                >
                  Link to Curriculum Skill (Optional)
                </label>
                <select
                  id={skillSelectId}
                  value={selectedSkillId}
                  onChange={(e) => setSelectedSkillId(e.target.value)}
                  className="w-full px-3 py-2 rounded-xl border border-beige-300 dark:border-brand-900/60 bg-white dark:bg-[#241d1d] text-xs font-medium text-[#2e2322] dark:text-[#f7ede6] outline-none focus:ring-2 focus:ring-brand-500"
                >
                  <option value="">General Study Material</option>
                  {skills.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.title}
                    </option>
                  ))}
                </select>
              </div>

              {uploading && (
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-brand-700 dark:text-brand-300 block">
                    Extracting text, chunking, and embedding vectors...
                  </label>
                  <progress className="w-full h-2 rounded-full accent-brand-600" />
                </div>
              )}

              {uploadBanner && (
                <div className="p-3 rounded-xl bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-800 text-xs text-emerald-800 dark:text-emerald-200 flex items-center gap-2">
                  <CheckCircle2 className="w-4 h-4 shrink-0 text-emerald-600" />
                  <span>{uploadBanner}</span>
                </div>
              )}

              <button
                type="submit"
                disabled={uploading}
                className="w-full inline-flex items-center justify-center gap-2 py-2.5 px-4 rounded-xl text-xs font-bold text-white bg-gradient-to-r from-brand-600 to-electric-600 hover:from-brand-500 hover:to-electric-500 shadow-sm disabled:opacity-60 transition-all"
              >
                <UploadCloud className="w-4 h-4" />
                <span>{uploading ? 'Indexing Chunks...' : 'Upload & Index Material'}</span>
              </button>
            </form>
          </section>

          {/* Materials Library */}
          <section className="glass-card rounded-3xl p-6 border border-beige-200 dark:border-brand-900/50 space-y-4">
            <div className="flex items-center justify-between border-b border-beige-200/80 dark:border-brand-900/40 pb-3">
              <div className="flex items-center gap-2">
                <BookOpen className="w-4 h-4 text-brand-600 dark:text-brand-400" />
                <h2 className="font-display font-bold text-sm text-[#2e2322] dark:text-[#f7ede6]">
                  Materials Library ({materials.length})
                </h2>
              </div>
              <span className="text-[10px] font-mono text-[#786866] dark:text-[#aa9896] flex items-center gap-1">
                <Filter className="w-3 h-3" />
                <span>Click to scope Q&amp;A</span>
              </span>
            </div>

            <div className="space-y-2 max-h-80 overflow-y-auto pr-1">
              <button
                type="button"
                onClick={() => setFilterMaterialId(null)}
                className={`w-full text-left p-3 rounded-xl border text-xs transition-all flex items-center justify-between ${
                  filterMaterialId === null
                    ? 'border-brand-500 bg-brand-50/80 dark:bg-brand-950/50 font-bold text-brand-800 dark:text-brand-200'
                    : 'border-beige-200 dark:border-brand-900/40 text-[#786866] dark:text-[#aa9896] hover:border-brand-300'
                }`}
              >
                <span>All Uploaded Notes</span>
                <span className="text-[10px] font-mono">
                  {materials.reduce((acc, m) => acc + m.chunk_count, 0)} chunks
                </span>
              </button>

              {materials.length === 0 ? (
                <p className="text-xs text-[#786866] dark:text-[#aa9896] py-4 text-center">
                  No notes uploaded yet. Upload a PDF or Markdown file above to start asking cited questions.
                </p>
              ) : (
                materials.map((mat) => {
                  const active = filterMaterialId === mat.id;
                  return (
                    <button
                      key={mat.id}
                      type="button"
                      onClick={() => setFilterMaterialId(mat.id)}
                      className={`w-full text-left p-3 rounded-xl border text-xs transition-all space-y-1 ${
                        active
                          ? 'border-brand-500 bg-brand-50/80 dark:bg-brand-950/50 ring-2 ring-brand-500/20'
                          : 'border-beige-200 dark:border-brand-900/40 bg-white/70 dark:bg-[#241d1d] hover:border-brand-300'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-bold text-[#2e2322] dark:text-[#f7ede6] truncate flex items-center gap-1.5">
                          <FileText className="w-3.5 h-3.5 text-brand-500 shrink-0" />
                          <span className="truncate">{mat.filename}</span>
                        </span>
                        <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-beige-100 dark:bg-[#332826] text-[#6e5541] dark:text-[#d3c4be] shrink-0">
                          {mat.chunk_count} chunks
                        </span>
                      </div>
                      {mat.skill_id && (
                        <div className="text-[10px] font-mono text-brand-700 dark:text-brand-300">
                          Skill: {mat.skill_id}
                        </div>
                      )}
                    </button>
                  );
                })
              )}
            </div>
          </section>
        </div>

        {/* Right Column: Cited Q&A Panel */}
        <section className="lg:col-span-7 glass-card rounded-3xl p-6 border border-beige-200 dark:border-brand-900/50 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-beige-200/80 dark:border-brand-900/40 pb-3">
            <div className="flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-brand-600 dark:text-brand-400" />
              <h2 className="font-display font-bold text-sm text-[#2e2322] dark:text-[#f7ede6]">
                Cited Q&amp;A Over Your Study Materials
              </h2>
            </div>
            <span className="text-[11px] font-mono px-2.5 py-0.5 rounded-full bg-beige-100 dark:bg-[#2b2120] text-[#6e5541] dark:text-[#d3c4be]">
              Scope:{' '}
              {filterMaterialId
                ? materials.find((m) => m.id === filterMaterialId)?.filename || 'Selected Note'
                : 'All Notes'}
            </span>
          </div>

          <search>
            <form onSubmit={handleAsk} className="space-y-3">
              <label
                htmlFor={questionInputId}
                className="block text-xs font-semibold text-[#2e2322] dark:text-[#f7ede6]"
              >
                Ask a concept, bug, or invariant question grounded in your notes
              </label>
              <div className="flex flex-col sm:flex-row gap-2">
                <input
                  id={questionInputId}
                  type="search"
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  placeholder="e.g., Why did Node 25 violate the left subtree rule in BST?"
                  className="flex-1 px-4 py-2.5 rounded-xl border border-beige-300 dark:border-brand-900/60 bg-white dark:bg-[#241d1d] text-xs sm:text-sm text-[#2e2322] dark:text-[#f7ede6] outline-none focus:ring-2 focus:ring-brand-500"
                />
                <button
                  type="submit"
                  disabled={asking}
                  className="inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded-xl text-xs font-bold text-white bg-gradient-to-r from-brand-600 to-electric-600 hover:from-brand-500 hover:to-electric-500 shadow-sm disabled:opacity-60 transition-all shrink-0"
                >
                  <Search className="w-3.5 h-3.5" />
                  <span>{asking ? 'Searching...' : 'Ask My Notes'}</span>
                </button>
              </div>
            </form>
          </search>

          {ragResponse && (
            <div className="space-y-4 pt-2">
              <div className="p-5 rounded-2xl bg-beige-50 dark:bg-[#241d1d] border border-beige-200 dark:border-brand-900/50 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span
                      className={`px-2.5 py-0.5 rounded-full text-[11px] font-mono font-bold uppercase ${
                        ragResponse.confidence === 'high'
                          ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300'
                          : ragResponse.confidence === 'medium'
                            ? 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300'
                            : 'bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300'
                      }`}
                    >
                      Confidence: {ragResponse.confidence}
                    </span>
                    <span className="px-2.5 py-0.5 rounded-full text-[11px] font-mono bg-brand-100 dark:bg-brand-950 text-brand-800 dark:text-brand-200">
                      {ragResponse.meta.mode}
                    </span>
                  </div>
                  <span className="text-[11px] font-mono text-[#786866] dark:text-[#aa9896]">
                    {ragResponse.meta.model} • {ragResponse.meta.latency_ms}ms
                  </span>
                </div>

                <p className="text-xs sm:text-sm text-[#2e2322] dark:text-[#f7ede6] leading-relaxed whitespace-pre-wrap">
                  {ragResponse.answer}
                </p>
              </div>

              <div className="space-y-2">
                <h3 className="text-xs font-bold uppercase tracking-wider text-[#786866] dark:text-[#aa9896]">
                  Verified Citations ({ragResponse.citations.length})
                </h3>
                {ragResponse.citations.length === 0 ? (
                  <p className="text-xs text-[#786866] dark:text-[#aa9896]">
                    No retrieved passages met the minimum cosine similarity gate.
                  </p>
                ) : (
                  <div className="space-y-2">
                    {ragResponse.citations.map((cit, idx) => (
                      <details
                        key={`${cit.chunk_id}-${idx}`}
                        open={idx === 0}
                        className="rounded-2xl border border-beige-200 dark:border-brand-900/50 bg-white/80 dark:bg-[#241d1d] p-3.5"
                      >
                        <summary className="cursor-pointer text-xs font-semibold text-[#2e2322] dark:text-[#f7ede6] flex items-center justify-between gap-2">
                          <span>
                            [{idx + 1}] {cit.filename} — Page {cit.page_number}
                          </span>
                          <span className="text-[11px] font-mono text-brand-700 dark:text-brand-300">
                            Cosine: {cit.score.toFixed(3)}
                          </span>
                        </summary>
                        <blockquote className="mt-3 pt-3 border-t border-beige-200/70 dark:border-brand-900/40 text-xs text-[#5a4536] dark:text-[#d3c4be] leading-relaxed whitespace-pre-wrap font-mono">
                          {cit.excerpt}
                        </blockquote>
                      </details>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
};
