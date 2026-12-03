import type { CreateSessionResponse } from "../types/interactiveHtml";

export function normalizeLessonId(lessonId: string): string {
  return lessonId.startsWith("partial_lesson_") ? lessonId.slice("partial_".length) : lessonId;
}

function sessionKeys(lessonId: string): string[] {
  const canonicalId = normalizeLessonId(lessonId);
  const ids = [canonicalId];
  if (canonicalId.startsWith("lesson_")) ids.push(`partial_${canonicalId}`);
  return ids.map((id) => `interactive-html-session:${id}`);
}

export function readStoredSession(lessonId: string, contentRevision = ""): CreateSessionResponse | null {
  const canonicalId = normalizeLessonId(lessonId);
  for (const key of sessionKeys(canonicalId)) {
    try {
      const raw = localStorage.getItem(key);
      if (!raw) continue;
      const parsed = JSON.parse(raw) as Partial<CreateSessionResponse> & { content_revision?: string };
      if (parsed.session_id && parsed.lesson_id && normalizeLessonId(parsed.lesson_id) === canonicalId
          && (parsed.content_revision ?? "") === contentRevision) {
        return { session_id: parsed.session_id, lesson_id: canonicalId, state: parsed.state ?? {} };
      }
    } catch {
      localStorage.removeItem(key);
    }
  }
  return null;
}

export function storeSession(session: CreateSessionResponse, contentRevision = ""): void {
  const [key, partialKey] = sessionKeys(session.lesson_id);
  localStorage.setItem(key, JSON.stringify({ ...session, lesson_id: normalizeLessonId(session.lesson_id), content_revision: contentRevision }));
  if (partialKey) localStorage.removeItem(partialKey);
}

export function clearStoredSession(lessonId: string): void {
  for (const key of sessionKeys(lessonId)) localStorage.removeItem(key);
}
