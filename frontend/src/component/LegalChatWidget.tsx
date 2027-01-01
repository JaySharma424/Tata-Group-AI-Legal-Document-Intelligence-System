import React, { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import {
  AlertCircle,
  Award,
  Loader2,
  Maximize2,
  Minimize2,
  RotateCcw,
  Send,
  X,
} from 'lucide-react';
import { API_BASE_URL } from '../config/api';

interface ChatReference {
  ref: string;
  text: string;
}

interface ChatMessage {
  role: 'user' | 'assistant';
  text: string;
  references?: ChatReference[];
}

const initialMessage: ChatMessage = {
  role: 'assistant',
  text: 'Welcome. I am Aadhya, your legal and governance assistant. Ask about the selected document, contract risks, or approved policy guidance.',
};

function getChatError(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    const detail = error.response?.data?.detail;
    if (typeof detail === 'string' && detail.trim()) return detail;
    if (status === 401) return 'Your session has expired. Sign in again, then retry your question.';
    if (status === 403) return 'You do not have access to the selected document.';
    if (status === 404) return 'The selected document was not found. Select it again and retry.';
    if (status === 422) return 'The question could not be processed. Enter a shorter question and try again.';
    if (status === 502) return 'The AI provider could not answer. Check the active provider and model in Admin settings.';
    if (status === 503) return 'The AI provider or policy search is temporarily unavailable. Try again shortly.';
    if (error.code === 'ECONNABORTED') return 'The request timed out. Try a shorter question or retry in a moment.';
    if (!error.response) return 'The chat service could not be reached. Check your connection and retry.';
  }
  if (error instanceof Error && error.message) return error.message;
  return 'The chat request failed. Try again.';
}

export function LegalChatWidget({ currentDocumentId }: { currentDocumentId?: string }) {
  const [isOpen, setIsOpen] = useState(false);
  const [isExpanded, setIsExpanded] = useState(false);
  const [input, setInput] = useState('');
  const [messages, setMessages] = useState<ChatMessage[]>([initialMessage]);
  const [isLoading, setIsLoading] = useState(false);
  const [errorMessage, setErrorMessage] = useState('');
  const [lastFailedQuery, setLastFailedQuery] = useState('');
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages, isOpen, isExpanded, isLoading, errorMessage]);

  useEffect(() => {
    setMessages([initialMessage]);
    setErrorMessage('');
    setLastFailedQuery('');
  }, [currentDocumentId]);

  const sendMessage = async (retryQuery?: string) => {
    const userText = (retryQuery ?? input).trim();
    if (!userText || isLoading) return;

    if (!retryQuery) {
      setMessages((previous) => [...previous, { role: 'user', text: userText }]);
      setInput('');
    }
    setErrorMessage('');
    setLastFailedQuery('');
    setIsLoading(true);

    try {
      const token = sessionStorage.getItem('access_token');
      if (!token) {
        throw new Error('Your session has expired. Sign in again to use the legal assistant.');
      }

      const historyMessages = messages[messages.length - 1]?.role === 'user'
        && messages[messages.length - 1]?.text === userText
        ? messages.slice(0, -1)
        : messages;
      const history = historyMessages.slice(-8).map(({ role, text }) => ({ role, text }));
      const response = await axios.post<{
        answer?: string;
        references?: ChatReference[];
      }>(
        `${API_BASE_URL}/chat/query`,
        {
          query: userText,
          document_id: currentDocumentId || null,
          chat_history: history,
        },
        {
          headers: { Authorization: `Bearer ${token}` },
          timeout: 100000,
        },
      );

      const answer = response.data?.answer;
      if (typeof answer !== 'string' || !answer.trim()) {
        throw new Error('The chat service returned an empty answer. Retry or ask a shorter question.');
      }

      setMessages((previous) => [
        ...previous,
        {
          role: 'assistant',
          text: answer.trim(),
          references: Array.isArray(response.data.references)
            ? response.data.references.filter(
                (reference) => typeof reference?.ref === 'string' && typeof reference?.text === 'string',
              ).slice(0, 5)
            : [],
        },
      ]);
    } catch (error) {
      setErrorMessage(getChatError(error));
      setLastFailedQuery(userText);
    } finally {
      setIsLoading(false);
      inputRef.current?.focus();
    }
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      void sendMessage();
    }
  };

  if (!isOpen) {
    return (
      <button
        type="button"
        onClick={() => setIsOpen(true)}
        aria-label="Open Aadhya legal assistant"
        title="Open Aadhya legal assistant"
        className="fixed bottom-6 right-6 z-50 flex h-14 w-14 items-center justify-center rounded-full border border-[#00A3E0]/50 bg-[#002B49] text-[#54C8F5] shadow-xl transition-colors hover:bg-[#003B73] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#54C8F5]"
      >
        <Award className="h-6 w-6" aria-hidden="true" />
      </button>
    );
  }

  return (
    <section
      aria-label="Aadhya legal assistant"
      className={`fixed inset-x-3 bottom-3 z-50 flex max-h-[calc(100dvh-1.5rem)] flex-col overflow-hidden rounded-2xl border border-[#17445C] bg-[#061A2B] font-sans shadow-2xl sm:inset-x-auto sm:bottom-6 sm:right-6 ${isExpanded ? 'h-[calc(100dvh-1.5rem)] sm:w-[min(620px,calc(100vw-3rem))] sm:h-[min(760px,82dvh)]' : 'h-[min(600px,calc(100dvh-1.5rem))] sm:w-[min(420px,calc(100vw-3rem))] sm:h-[min(600px,76dvh)]'}`}
      style={{ paddingBottom: 'env(safe-area-inset-bottom)' }}
    >
      <header className="flex shrink-0 items-center justify-between border-b border-[#17445C] bg-[#041322] px-4 py-3">
        <div className="flex min-w-0 items-center gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-[#176187] bg-[#0B3550]">
            <Award className="h-5 w-5 text-[#54C8F5]" aria-hidden="true" />
          </div>
          <div className="min-w-0">
            <h2 className="flex flex-wrap items-center gap-2 text-sm font-bold text-white">
              Aadhya
              <span className="rounded border border-[#1B607C] bg-[#0A2C40] px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wider text-[#77D5F5]">
                Legal AI
              </span>
            </h2>
            <p className="text-[11px] text-slate-400">Policy-grounded assistant</p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            onClick={() => setIsExpanded((value) => !value)}
            aria-label={isExpanded ? 'Restore chat size' : 'Expand chat'}
            className="rounded-lg p-2 text-slate-400 hover:bg-[#12344B] hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#54C8F5]"
          >
            {isExpanded ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
          </button>
          <button
            type="button"
            onClick={() => setIsOpen(false)}
            aria-label="Close chat"
            className="rounded-lg p-2 text-slate-400 hover:bg-[#12344B] hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-[#54C8F5]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </header>

      <div
        className="min-h-0 flex-1 space-y-4 overflow-y-auto bg-[#071827] p-4"
        aria-live="polite"
        aria-relevant="additions text"
      >
        {messages.map((message, index) => (
          <article key={`${message.role}-${index}`} className={`flex ${message.role === 'user' ? 'justify-end' : 'justify-start'}`}>
            <div
              className={`max-w-[88%] rounded-2xl p-3.5 text-sm leading-relaxed shadow-sm ${message.role === 'user' ? 'rounded-br-sm border border-[#155B7B] bg-[#0C3A55] text-white' : 'rounded-bl-sm border border-[#183B50] bg-[#0B2639] text-slate-100'}`}
            >
              <p className="whitespace-pre-wrap break-words">
                {message.text.split(/\*\*(.*?)\*\*/g).map((part, partIndex) =>
                  partIndex % 2 === 1 ? <strong key={partIndex}>{part}</strong> : part,
                )}
              </p>
              {message.references && message.references.length > 0 && (
                <div className="mt-3 border-t border-white/10 pt-2">
                  <p className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[#77D5F5]">Policy references</p>
                  <ul className="space-y-1">
                    {message.references.map((reference, referenceIndex) => (
                      <li key={`${reference.ref}-${referenceIndex}`} className="text-[11px] text-slate-300">
                        <span className="font-semibold text-[#9ADCF4]">{reference.ref}</span>
                        <span className="ml-1 line-clamp-2">{reference.text}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </article>
        ))}

        {isLoading && (
          <div className="flex items-center gap-2 text-xs text-slate-400" role="status">
            <Loader2 className="h-4 w-4 animate-spin text-[#54C8F5]" aria-hidden="true" />
            Searching policy context and preparing an answer…
          </div>
        )}

        {errorMessage && (
          <div className="rounded-xl border border-rose-400/30 bg-rose-950/30 p-3 text-sm text-rose-100" role="alert">
            <div className="flex items-start gap-2">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-300" aria-hidden="true" />
              <p className="min-w-0 flex-1">{errorMessage}</p>
            </div>
            <button
              type="button"
              onClick={() => void sendMessage(lastFailedQuery)}
              disabled={isLoading || !lastFailedQuery}
              className="mt-2 inline-flex items-center gap-1.5 rounded-lg border border-rose-300/30 px-2.5 py-1.5 text-xs font-semibold text-rose-100 hover:bg-rose-900/40 disabled:opacity-50"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              Try again
            </button>
          </div>
        )}
        <div ref={messagesEndRef} />
      </div>

      <form
        className="shrink-0 border-t border-[#17445C] bg-[#041322] p-3"
        onSubmit={(event) => {
          event.preventDefault();
          void sendMessage();
        }}
      >
        <div className="flex items-end gap-2">
          <label className="sr-only" htmlFor="aadhya-chat-input">Ask Aadhya a question</label>
          <textarea
            id="aadhya-chat-input"
            ref={inputRef}
            value={input}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Ask about a clause, risk, or policy…"
            className="max-h-28 min-h-11 min-w-0 flex-1 resize-y rounded-xl border border-[#1B455D] bg-[#0B2639] px-3.5 py-3 text-sm text-white outline-none placeholder:text-slate-500 focus:border-[#54C8F5] focus-visible:ring-2 focus-visible:ring-[#54C8F5]/30"
            rows={2}
            disabled={isLoading}
          />
          <button
            type="submit"
            disabled={!input.trim() || isLoading}
            aria-label="Send question"
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-[#176187] bg-[#0B3A56] text-[#8BDDF8] transition-colors hover:bg-[#105172] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#54C8F5] disabled:cursor-not-allowed disabled:opacity-40"
          >
            {isLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
          </button>
        </div>
        <p className="mt-2 text-[10px] text-slate-500">Enter to send · Shift + Enter for a new line</p>
      </form>
    </section>
  );
}
