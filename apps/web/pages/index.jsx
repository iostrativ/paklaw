import { useCallback, useEffect, useRef, useState } from 'react';
import Head from 'next/head';
import { flushSync } from 'react-dom';

const API_URL = process.env.NEXT_PUBLIC_API_BASE_URL || 'http://127.0.0.1:8002';
const HISTORY_STORAGE_KEY = 'paklaw-conversations-v1';
const DISCLAIMER =
  'This AI assistant provides general information about Pakistani laws and legal rights. It does not provide professional legal advice.';

const EXAMPLE_QUESTIONS = [
  'What fundamental rights do I have under Pakistan’s Constitution?',
  'What does Article 25 of the Constitution say?',
  'What are my rights if I am arrested?',
  'How can I request information from a federal government department?',
];

const JURISDICTIONS = [
  'Federal',
  'Punjab',
  'Sindh',
  'Khyber Pakhtunkhwa',
  'Balochistan',
];

const TOPIC_CARDS = [
  {
    title: 'Constitution & rights',
    icon: 'shield',
    questions: ['What fundamental rights do I have?', 'What does Article 25 say?'],
  },
  {
    title: 'Arrest & criminal process',
    icon: 'scale',
    questions: ['What are my rights if I am arrested?', 'When must an arrested person be brought before a magistrate?'],
  },
  {
    title: 'Work & labour',
    icon: 'user',
    questions: ['What does the Bonded Labour System (Abolition) Act do?', 'What federal laws protect workers?'],
  },
  {
    title: 'Education',
    icon: 'info',
    questions: ['What does Article 25A say?', 'Who has a right to free and compulsory education?'],
  },
  {
    title: 'Access to information',
    icon: 'info',
    questions: ['How can I request information from a federal department?', 'What is the right to access information?'],
  },
  {
    title: 'Banking & finance',
    icon: 'home',
    questions: ['What does the Banking Companies Ordinance regulate?', 'What rules apply to banking companies?'],
  },
  {
    title: 'Business & companies',
    icon: 'home',
    questions: ['How is a company registered in Pakistan?', 'What does the Companies Act cover?'],
  },
  {
    title: 'Legal sources',
    icon: 'scale',
    questions: ['How do I find the official text of a federal law?', 'How can I check which law applies to my question?'],
  },
];

const PAKISTAN_CODE_URL = 'https://www.pakistancode.gov.pk/alpha/sHyuRiF.php';

function Icon({ name, size = 18 }) {
  const paths = {
    arrow: <><path d="M4 10h12" /><path d="m11 5 5 5-5 5" /></>,
    arrowUpRight: <><path d="M7 17 17 7" /><path d="M7 7h10v10" /></>,
    chevron: <path d="m7 10 5 5 5-5" />,
    copy: <><rect x="8" y="8" width="11" height="12" rx="2" /><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h3" /></>,
    external: <><path d="M13 4h7v7" /><path d="m20 4-9 9" /><path d="M18 13v5a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h5" /></>,
    history: <><path d="M3 12a9 9 0 1 0 2.64-6.36L3 8" /><path d="M3 3v5h5" /><path d="M12 7v5l3 2" /></>,
    home: <><path d="m3 10 9-7 9 7" /><path d="M5 9v11h14V9" /><path d="M9 20v-6h6v6" /></>,
    info: <><circle cx="12" cy="12" r="9" /><path d="M12 11v5" /><path d="M12 8h.01" /></>,
    moon: <path d="M20.5 14.5A8.5 8.5 0 0 1 9.5 3.6 8.5 8.5 0 1 0 20.5 14.5Z" />,
    menu: <><path d="M4 6h16M4 12h16M4 18h16" /></>,
    plus: <><path d="M12 5v14" /><path d="M5 12h14" /></>,
    scale: <><path d="M12 3v18" /><path d="M5 7h14" /><path d="M7 7 3.5 14h7L7 7Z" /><path d="m17 7-3.5 7h7L17 7Z" /><path d="M8 21h8" /></>,
    shield: <><path d="M12 3 20 6v5c0 5-3.4 8.5-8 10-4.6-1.5-8-5-8-10V6l8-3Z" /><path d="m9 12 2 2 4-4" /></>,
    sparkles: <><path d="m12 3 1.6 5.4L19 10l-5.4 1.6L12 17l-1.6-5.4L5 10l5.4-1.6L12 3Z" /><path d="m19 15 .8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8L19 15Z" /><path d="m5 3 .6 1.4L7 5l-1.4.6L5 7l-.6-1.4L3 5l1.4-.6L5 3Z" /></>,
    sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42M2 12h2m16 0h2M4.93 19.07l1.42-1.42m11.3-11.3 1.42-1.42" /></>,
    trash: <><path d="M3 6h18" /><path d="M8 6V4h8v2" /><path d="m19 6-1 14H6L5 6" /><path d="M10 11v5M14 11v5" /></>,
    user: <><circle cx="12" cy="8" r="4" /><path d="M5 21a7 7 0 0 1 14 0" /></>,
    x: <><path d="m18 6-12 12M6 6l12 12" /></>,
  };

  return (
    <svg
      aria-hidden="true"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {paths[name]}
    </svg>
  );
}

function QuestionComposer({
  value,
  onChange,
  onSubmit,
  loading,
  jurisdiction,
  onJurisdictionChange,
  jurisdictionError,
  variant = 'welcome',
}) {
  const textareaRef = useRef(null);

  const resizeTextarea = useCallback(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.style.height = 'auto';
    textarea.style.height = `${Math.min(textarea.scrollHeight, 180)}px`;
  }, []);

  useEffect(() => {
    resizeTextarea();
  }, [value, resizeTextarea]);

  function handleKeyDown(event) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      onSubmit(value, jurisdiction);
    }
  }

  function handleSubmit(event) {
    event.preventDefault();
    onSubmit(value, jurisdiction);
  }

  return (
    <>
      <div className="jurisdiction-picker">
        <label htmlFor={`jurisdiction-${variant}`}>Where does the issue arise?</label>
        <select
          id={`jurisdiction-${variant}`}
          value={jurisdiction}
          onChange={(event) => onJurisdictionChange(event.target.value)}
          disabled={loading}
          aria-describedby={`jurisdiction-help-${variant}`}
        >
          <option value="">Select a jurisdiction…</option>
          {JURISDICTIONS.map((item) => <option key={item} value={item}>{item}</option>)}
          <option value="unsure">Not sure / compare</option>
        </select>
        <p id={`jurisdiction-help-${variant}`}>
          Choose where the event, work, property, or government action is located—not where you live.
        </p>
        {jurisdictionError && <p className="jurisdiction-error" role="alert">{jurisdictionError}</p>}
      </div>
      <form className={`composer composer-${variant}`} onSubmit={handleSubmit}>
        <label className="visually-hidden" htmlFor={`question-${variant}`}>
          Ask a question about Pakistani law
        </label>
        <span className="composer-leading" aria-hidden="true"><Icon name="sparkles" size={18} /></span>
        <textarea
          ref={textareaRef}
          id={`question-${variant}`}
          rows={1}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="Ask a question about your rights…"
          disabled={loading}
          aria-describedby={`composer-hint-${variant}`}
        />
        <div className="composer-bottom">
          <span id={`composer-hint-${variant}`} className="composer-hint">
            <span className="keyboard-hint">Shift + Enter</span> for a new line
          </span>
          <button
            className="send-button"
            type="submit"
            aria-label="Send question"
            disabled={loading || !value.trim() || !jurisdiction}
          >
            {loading ? <span className="button-spinner" /> : <Icon name="arrow" size={19} />}
          </button>
        </div>
      </form>
    </>
  );
}

function renderInlineText(text, sources, citations, onOpenSource) {
  const sourceById = new Map(
    sources.map((source) => [source.provision_id.toLowerCase(), source])
  );
  const citationOrder = new Map(
    citations.map((provisionId, index) => [provisionId.toLowerCase(), index + 1])
  );
  const ids = [...sourceById.keys()].sort((a, b) => b.length - a.length);
  if (!ids.length) return text;

  const pattern = new RegExp(`(${ids.map(escapeRegExp).join('|')})`, 'gi');
  return text.split(pattern).map((part, index) => {
    const source = sourceById.get(part.toLowerCase());
    if (!source) return part;
    return (
      <button
        className="inline-citation"
        type="button"
        key={`${part}-${index}`}
        onClick={() => onOpenSource(source)}
        aria-label={`Open citation ${citationOrder.get(part.toLowerCase())}: ${source.document_title || source.provision_id}`}
      >
        {citationOrder.get(part.toLowerCase())}
      </button>
    );
  });
}

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

// Render inline Markdown: **bold**, *italic*, and `code`.
function renderInlineMarkdown(text, sources, citations, onOpenSource) {
  const pattern = /(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/g;
  return text.split(pattern).map((part, index) => {
    if (/^\*\*[^*]+\*\*$/.test(part)) {
      return <strong key={index}>{renderInlineText(part.slice(2, -2), sources, citations, onOpenSource)}</strong>;
    }
    if (/^\*[^*]+\*$/.test(part)) {
      return <em key={index}>{renderInlineText(part.slice(1, -1), sources, citations, onOpenSource)}</em>;
    }
    if (/^`[^`]+`$/.test(part)) {
      return <code key={index}>{part.slice(1, -1)}</code>;
    }
    return renderInlineText(part, sources, citations, onOpenSource);
  });
}

function FormattedAnswer({ answer, sources, citations, onOpenSource }) {
  const blocks = answer.split(/\n\s*\n/).map((block) => block.trim()).filter(Boolean);

  return blocks.map((block, index) => {
    const lines = block.split('\n').map((line) => line.trim()).filter(Boolean);
    const heading = lines[0].match(/^#{1,3}\s+(.+)$/);
    if (heading && lines.length === 1) {
      return <h3 key={index}>{renderInlineMarkdown(heading[1], sources, citations, onOpenSource)}</h3>;
    }

    if (lines.every((line) => /^[-*]\s+/.test(line))) {
      return (
        <ul key={index}>
          {lines.map((line, lineIndex) => (
            <li key={lineIndex}>
              {renderInlineMarkdown(line.replace(/^[-*]\s+/, ''), sources, citations, onOpenSource)}
            </li>
          ))}
        </ul>
      );
    }

    if (lines.every((line) => /^\d+[.)]\s+/.test(line))) {
      return (
        <ol key={index}>
          {lines.map((line, lineIndex) => (
            <li key={lineIndex}>
              {renderInlineMarkdown(line.replace(/^\d+[.)]\s+/, ''), sources, citations, onOpenSource)}
            </li>
          ))}
        </ol>
      );
    }

    return (
      <p key={index}>
        {lines.map((line, lineIndex) => (
          <span key={lineIndex}>
            {renderInlineMarkdown(line.replace(/^#{1,3}\s+/, ''), sources, citations, onOpenSource)}
            {lineIndex < lines.length - 1 && <br />}
          </span>
        ))}
      </p>
    );
  });
}

function SourcePanel({ source, onClose }) {
  useEffect(() => {
    function handleKeyDown(event) {
      if (event.key === 'Escape') onClose();
    }
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onClose]);

  if (!source) return null;
  const safeSourceUrl = isSafeHttpUrl(source.source_url) ? source.source_url : null;
  const possiblyOutdated = [source.document_status, source.version_status].some((status) =>
    typeof status === 'string' && /outdated|superseded|expired|inactive/i.test(status)
  );
  const currentnessNotRecorded = !source.document_status && !source.version_status;
  const datesNotRecorded = !source.publication_date && !source.effective_period;

  return (
    <div className="source-overlay" onMouseDown={onClose}>
      <aside
        className="source-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="source-panel-title"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="source-panel-header">
          <div>
            <p className="source-kicker">Legal database source</p>
            <h2 id="source-panel-title">Source details</h2>
          </div>
          <button className="icon-button" type="button" onClick={onClose} aria-label="Close source details">
            <Icon name="x" />
          </button>
        </div>

        <div className="source-panel-body">
          <div className="source-status">
            <Icon name="shield" size={17} />
            <span>Retrieved from the indexed legal database</span>
          </div>
          <p className="source-provision">{source.provision_id}</p>
          <h3 className="source-document-title">{source.document_title || 'Legal document'}</h3>
          {source.heading && <p className="source-heading">{source.heading}</p>}

          <div className="source-excerpt">
            <p className="source-section-label">Relevant excerpt</p>
            <blockquote>{source.excerpt}</blockquote>
          </div>

          {source.under_review && (
            <p className="source-warning" role="note">
              Pakistan Code marks this copy as under review. Its currentness has not been verified; check Gazette notifications before relying on it.
            </p>
          )}
          {possiblyOutdated && (
            <p className="source-warning" role="note">
              The database status indicates this source may no longer be current.
            </p>
          )}
          {currentnessNotRecorded && (
            <p className="source-warning" role="note">
              The database does not record a verification or currentness status for this source.
            </p>
          )}
          {datesNotRecorded && (
            <p className="source-warning" role="note">
              Publication and effective dates are not recorded. Check the original document to confirm it is up to date.
            </p>
          )}

          <dl className="source-metadata">
            {source.institution && (
              <>
                <dt>Published by</dt>
                <dd>{source.institution}</dd>
              </>
            )}
            {source.jurisdiction && (
              <>
                <dt>Jurisdiction</dt>
                <dd>{source.jurisdiction}</dd>
              </>
            )}
            {source.publication_date && (
              <>
                <dt>Publication date</dt>
                <dd>{source.publication_date}</dd>
              </>
            )}
            {source.effective_period && (
              <>
                <dt>Effective period</dt>
                <dd>{source.effective_period}</dd>
              </>
            )}
            {source.retrieved_at && (
              <>
                <dt>Added to database</dt>
                <dd>{new Date(source.retrieved_at).toLocaleDateString()}</dd>
              </>
            )}
          </dl>

          <p className="source-live-note">
            This reference comes from the legal database, not a live web search.
          </p>
          {safeSourceUrl ? (
            <a className="source-open-link" href={safeSourceUrl} target="_blank" rel="noreferrer">
              Open original document <Icon name="external" size={16} />
            </a>
          ) : (
            <p className="source-unavailable">An original document link is not available for this source.</p>
          )}
        </div>
      </aside>
    </div>
  );
}

function SourceReferences({ turn, onOpenSource }) {
  const citationOrder = new Map(
    turn.citations.map((provisionId, index) => [provisionId, index + 1])
  );

  return (
    <aside className="conversation-sources" aria-label="Sources for the answer">
      <div className="conversation-sources-heading">
        <div>
          <h2>Sources</h2>
          <span>{turn.sources.length} from the legal database</span>
        </div>
      </div>
      <div className="reference-list">
        {turn.sources.map((source, index) => {
          const citationNumber = citationOrder.get(source.provision_id);
          const safeSourceUrl = isSafeHttpUrl(source.source_url) ? source.source_url : null;
          return (
            <details className="reference-card" key={`${turn.id}-${source.provision_id}`} open={index === 0}>
              <summary>
                <span className="reference-number">                {citationNumber || '·'}</span>
                <span className="reference-title">
                  <strong>{source.document_title || 'Legal document'}</strong>
                  {source.jurisdiction && <span>{source.jurisdiction}</span>}
                  <span>{source.heading || source.provision_id}</span>
                </span>
                <Icon name="chevron" size={16} />
              </summary>
              <div className="reference-content">
                {source.excerpt && <blockquote>{source.excerpt}</blockquote>}
                {source.under_review && (
                  <span className="reference-status">Currentness not verified</span>
                )}
                <div className="reference-actions">
                  <button type="button" className="reference-inspect" onClick={() => onOpenSource(source)}>
                    Inspect source
                  </button>
                  {safeSourceUrl && (
                    <a href={safeSourceUrl} target="_blank" rel="noreferrer" aria-label="Open original document">
                      <Icon name="external" size={15} />
                    </a>
                  )}
                </div>
              </div>
            </details>
          );
        })}
      </div>
    </aside>
  );
}

function isSafeHttpUrl(value) {
  if (typeof value !== 'string') return false;
  try {
    const url = new URL(value);
    return url.protocol === 'https:' || url.protocol === 'http:';
  } catch {
    return false;
  }
}

function isRecord(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function isStoredSource(source) {
  if (!isRecord(source) || typeof source.provision_id !== 'string') return false;
  const optionalTextFields = [
    'document_title',
    'jurisdiction',
    'heading',
    'excerpt',
    'source_url',
    'institution',
    'publication_date',
    'effective_period',
    'retrieved_at',
    'document_status',
    'version_status',
  ];
  return optionalTextFields.every((field) =>
    source[field] === undefined || source[field] === null || typeof source[field] === 'string'
  ) && (source.under_review === undefined || typeof source.under_review === 'boolean');
}

function isStoredTurn(turn) {
  if (!isRecord(turn) || typeof turn.id !== 'string' || typeof turn.question !== 'string') return false;
  if (turn.jurisdiction !== undefined && typeof turn.jurisdiction !== 'string') return false;
  if (turn.status === 'loading') return true;
  if (turn.status === 'error') return typeof turn.error === 'string';
  return turn.status === 'complete'
    && typeof turn.answer === 'string'
    && Array.isArray(turn.citations)
    && turn.citations.every((citation) => typeof citation === 'string')
    && Array.isArray(turn.sources)
    && turn.sources.every(isStoredSource);
}

function isStoredConversation(conversation) {
  return isRecord(conversation)
    && typeof conversation.id === 'string'
    && typeof conversation.title === 'string'
    && typeof conversation.createdAt === 'string'
    && typeof conversation.updatedAt === 'string'
    && Array.isArray(conversation.turns)
    && conversation.turns.every(isStoredTurn);
}

const SPLASH_SESSION_KEY = 'paklaw-splash-shown-v1';

function SplashOverlay({ onDone }) {
  const [leaving, setLeaving] = useState(false);

  useEffect(() => {
    try {
      window.sessionStorage.setItem(SPLASH_SESSION_KEY, '1');
    } catch {
      // Storage unavailable; splash still plays for this load.
    }
    const leaveTimer = window.setTimeout(() => setLeaving(true), 1800);
    const doneTimer = window.setTimeout(onDone, 2700);
    return () => {
      window.clearTimeout(leaveTimer);
      window.clearTimeout(doneTimer);
    };
  }, [onDone]);

  return (
    <div
      className={`splash-overlay ${leaving ? 'is-leaving' : ''}`}
      role="status"
      aria-label="Made with Paranine"
    >
      <div className="splash-content">
        <img className="splash-pakrights-logo" src="/pakrights-logo.png" alt="PakRights" />
        <img className="splash-paranine-logo" src="/paranine-logo.png" alt="Paranine" />
        <p className="splash-title">Made with <strong>Paranine</strong></p>
      </div>
    </div>
  );
}

export default function Home() {
  const [theme, setTheme] = useState('light');
  const [welcomeQuestion, setWelcomeQuestion] = useState('');
  const [followupQuestion, setFollowupQuestion] = useState('');
  const [jurisdiction, setJurisdiction] = useState('');
  const [jurisdictionError, setJurisdictionError] = useState('');
  const [conversations, setConversations] = useState([]);
  const [activeConversationId, setActiveConversationId] = useState(null);
  const [historyReady, setHistoryReady] = useState(false);
  const [historyWritable, setHistoryWritable] = useState(false);
  const [historyError, setHistoryError] = useState('');
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [pendingDeleteId, setPendingDeleteId] = useState(null);
  const [selectedSource, setSelectedSource] = useState(null);
  const [copiedTurn, setCopiedTurn] = useState(null);
  const [copyError, setCopyError] = useState('');
  const [splashDone, setSplashDone] = useState(false);
  const [splashMounted, setSplashMounted] = useState(false);

  useEffect(() => {
    // Show the splash on every full page load. Decide on the client only to
    // avoid SSR hydration mismatch (sessionStorage is unavailable on the
    // server). Skip when the page was restored from the back/forward cache.
    const navigation = window.performance?.getEntriesByType?.('navigation')?.[0];
    const fromBfcache = navigation?.type === 'back_forward';
    if (fromBfcache) {
      setSplashDone(true);
      return;
    }
    setSplashMounted(true);
  }, []);
  const latestTurnRef = useRef(null);
  const turnRefs = useRef({});
  const activeConversationIdRef = useRef(null);

  useEffect(() => {
    try {
      const savedTheme = window.localStorage.getItem('paklaw-theme');
      const preferredTheme = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
      setTheme(savedTheme || preferredTheme);
    } catch {
      setHistoryError('Browser storage is unavailable; conversation history may not be saved.');
    }

    let canPersistHistory = true;
    try {
      const savedHistory = window.localStorage.getItem(HISTORY_STORAGE_KEY);
      if (savedHistory) {
        const stored = JSON.parse(savedHistory);
        if (
          !isRecord(stored)
          || stored.version !== 1
          || !Array.isArray(stored.conversations)
          || !stored.conversations.every(isStoredConversation)
        ) {
          throw new Error('Stored conversation history has an unsupported format.');
        }

        const restoredConversations = stored.conversations.map((conversation) => ({
          ...conversation,
          turns: conversation.turns.map((turn) => turn.status === 'loading'
            ? {
                ...turn,
                status: 'error',
                error: 'This request was interrupted before it finished. Try asking again.',
              }
            : turn),
        }));
        const storedActiveId = typeof stored.activeConversationId === 'string'
          && restoredConversations.some((conversation) => conversation.id === stored.activeConversationId)
          ? stored.activeConversationId
          : null;
        setConversations(restoredConversations);
        setActiveConversationId(storedActiveId);
        activeConversationIdRef.current = storedActiveId;
      }
    } catch {
      canPersistHistory = false;
      setHistoryError('Saved conversations could not be read. Existing browser data was left unchanged.');
    }
    setHistoryWritable(canPersistHistory);
    setHistoryReady(true);
  }, []);

  useEffect(() => {
    if (!historyReady || !historyWritable) return;
    try {
      window.localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify({
        version: 1,
        activeConversationId,
        conversations,
      }));
      setHistoryError('');
    } catch {
      setHistoryError('Conversation history could not be saved in this browser. Check available storage.');
      setHistoryWritable(false);
    }
  }, [activeConversationId, conversations, historyReady, historyWritable]);

  useEffect(() => {
    if (!sidebarOpen) return undefined;
    function closeOnEscape(event) {
      if (event.key === 'Escape') setSidebarOpen(false);
    }
    window.addEventListener('keydown', closeOnEscape);
    return () => window.removeEventListener('keydown', closeOnEscape);
  }, [sidebarOpen]);

  const activeConversation = conversations.find(
    (conversation) => conversation.id === activeConversationId
  );
  const turns = activeConversation ? activeConversation.turns : [];

  const closeSourcePanel = useCallback(() => setSelectedSource(null), []);

  function applyTheme(nextTheme) {
    setTheme(nextTheme);
    try {
      window.localStorage.setItem('paklaw-theme', nextTheme);
    } catch {
      setHistoryError('The appearance preference could not be saved in this browser.');
    }
  }

  function toggleTheme() {
    const nextTheme = theme === 'light' ? 'dark' : 'light';
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const supportsViewTransitions = typeof document.startViewTransition === 'function';
    if (!supportsViewTransitions || reduceMotion) {
      applyTheme(nextTheme);
      return;
    }
    // Wipe direction alternates with the toggle direction, like pulling the
    // curtain back the other way. The page stays fully visible throughout.
    document.documentElement.dataset.themeWipe = nextTheme === 'dark' ? 'ltr' : 'rtl';
    document.startViewTransition(() => {
      flushSync(() => applyTheme(nextTheme));
    });
  }

  function scrollToLatest() {
    requestAnimationFrame(() => latestTurnRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  }

  async function askQuestion(rawQuestion, selectedJurisdiction = jurisdiction) {
    const question = rawQuestion.trim();
    if (!historyReady || !question) return;
    if (!selectedJurisdiction) {
      setJurisdictionError('Select where the issue arises before asking.');
      return;
    }
    setJurisdictionError('');

    const now = new Date().toISOString();
    const conversationId = activeConversationIdRef.current
      || `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    const turnId = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    activeConversationIdRef.current = conversationId;
    setActiveConversationId(conversationId);
    setConversations((current) => {
      const existing = current.find((conversation) => conversation.id === conversationId);
      if (existing) {
        return current.map((conversation) => conversation.id === conversationId
          ? {
              ...conversation,
              updatedAt: now,
              turns: [...conversation.turns, {
                id: turnId,
                question,
                jurisdiction: selectedJurisdiction,
                status: 'loading',
              }],
            }
          : conversation);
      }

      return [{
        id: conversationId,
        title: question,
        createdAt: now,
        updatedAt: now,
        turns: [{
          id: turnId,
          question,
          jurisdiction: selectedJurisdiction,
          status: 'loading',
        }],
      }, ...current];
    });
    setWelcomeQuestion('');
    setFollowupQuestion('');
    setSidebarOpen(false);
    setCopyError('');
    scrollToLatest();

    try {
      const response = await fetch(`${API_URL}/ask`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question, jurisdiction: selectedJurisdiction }),
      });
      let payload;
      try {
        payload = await response.json();
      } catch {
        payload = {};
      }

      if (!response.ok) {
        const detail = typeof payload.detail === 'string' ? payload.detail : `Request failed (${response.status}).`;
        throw new Error(detail);
      }
      if (typeof payload.answer !== 'string') {
        throw new Error('The API returned an unexpected response. Please try again.');
      }

      const sources = Array.isArray(payload.sources)
        ? payload.sources.filter((source) => source && typeof source.provision_id === 'string')
        : [];
      const sourceIds = new Set(sources.map((source) => source.provision_id));
      const citations = Array.isArray(payload.citations)
        ? payload.citations.filter((citation) => typeof citation === 'string' && sourceIds.has(citation))
        : [];
      const shouldFollow = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 180;

      const completedAt = new Date().toISOString();
      setConversations((current) => current.map((conversation) =>
        conversation.id === conversationId
          ? {
              ...conversation,
              updatedAt: completedAt,
              turns: conversation.turns.map((turn) => turn.id === turnId
                ? {
                    ...turn,
                    status: 'complete',
                    answer: payload.answer,
                    citations,
                    sources,
                    disclaimer: typeof payload.disclaimer === 'string' ? payload.disclaimer : DISCLAIMER,
                  }
                : turn),
            }
          : conversation
      ));
      if (shouldFollow && activeConversationIdRef.current === conversationId) scrollToLatest();
    } catch (error) {
      const failedAt = new Date().toISOString();
      setConversations((current) => current.map((conversation) =>
        conversation.id === conversationId
          ? {
              ...conversation,
              updatedAt: failedAt,
              turns: conversation.turns.map((turn) => turn.id === turnId
                ? { ...turn, status: 'error', error: error.message || 'Unable to reach the legal information service.' }
                : turn),
            }
          : conversation
      ));
      if (activeConversationIdRef.current === conversationId) scrollToLatest();
    }
  }

  function startNewQuestion() {
    activeConversationIdRef.current = null;
    setActiveConversationId(null);
    turnRefs.current = {};
    setSelectedSource(null);
    setCopyError('');
    setPendingDeleteId(null);
    setWelcomeQuestion('');
    setFollowupQuestion('');
    setSidebarOpen(false);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function openConversation(conversation) {
    activeConversationIdRef.current = conversation.id;
    setActiveConversationId(conversation.id);
    setPendingDeleteId(null);
    setFollowupQuestion('');
    setSelectedSource(null);
    setCopyError('');
    setSidebarOpen(false);
    const lastTurnId = conversation.turns[conversation.turns.length - 1]?.id;
    if (lastTurnId) {
      requestAnimationFrame(() => turnRefs.current[lastTurnId]?.scrollIntoView({ behavior: 'smooth', block: 'end' }));
    }
  }

  function deleteConversation(conversation) {
    setConversations((current) => current.filter((item) => item.id !== conversation.id));
    setPendingDeleteId(null);
    if (activeConversationIdRef.current === conversation.id) {
      activeConversationIdRef.current = null;
      setActiveConversationId(null);
      setFollowupQuestion('');
      setWelcomeQuestion('');
      setSelectedSource(null);
      setCopyError('');
      turnRefs.current = {};
      window.scrollTo({ top: 0, behavior: 'smooth' });
    }
    setSidebarOpen(false);
  }

  function navigateToAsk() {
    setSidebarOpen(false);
    if (isConversation) {
      startNewQuestion();
      return;
    }
    document.getElementById('question-welcome')?.focus();
  }

  function navigateToTopics() {
    setSidebarOpen(false);
    if (isConversation) startNewQuestion();
    requestAnimationFrame(() => {
      document.getElementById('topics')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  }

  function chooseTopicQuestion(question) {
    setWelcomeQuestion(question);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  async function copyAnswer(turn) {
    try {
      await navigator.clipboard.writeText(turn.answer);
      setCopiedTurn(turn.id);
      setCopyError('');
      window.setTimeout(() => setCopiedTurn(null), 1800);
    } catch {
      setCopyError('Could not copy the answer. Check your browser clipboard permissions.');
    }
  }

  const isConversation = turns.length > 0;
  const latestSourcedTurn = [...turns].reverse().find(
    (turn) => turn.status === 'complete' && turn.sources && turn.sources.length > 0
  );

  return (
    <div className="app-shell" data-theme={theme}>
      <Head>
        <title>PakRights - Know your rights!</title>
        <meta name="description" content="Understand Pakistani laws and your rights with clear explanations backed by cited legal sources." />
        <link rel="icon" type="image/png" href="/favicon.png" />
      </Head>
      {splashMounted && !splashDone && (
        <SplashOverlay onDone={() => setSplashDone(true)} />
      )}
      <div className="app-layout">
        <aside className={`sidebar ${sidebarOpen ? 'is-open' : ''}`} aria-label="Conversation sidebar">
          <div className="sidebar-header">
            <a className="brand sidebar-brand" href="/" aria-label="PakRights - Know your rights!" onClick={(event) => { event.preventDefault(); startNewQuestion(); }}>
              <img className="sidebar-logo" src="/pakrights-logo.png" alt="PakRights - Know your rights!" />
            </a>
            <button className="icon-button sidebar-close" type="button" onClick={() => setSidebarOpen(false)} aria-label="Close sidebar">
              <Icon name="x" size={17} />
            </button>
          </div>
          <button className="sidebar-new-question" type="button" onClick={startNewQuestion} disabled={!historyReady}>
            <Icon name="plus" size={17} />
            <span>New question</span>
          </button>
          <section className="recent-questions" aria-labelledby="conversation-list-title">
            <p id="conversation-list-title">Conversations</p>
            <div className="recent-list">
              {[...conversations]
                .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))
                .map((conversation) => (
                  <div className="sidebar-conversation-row" key={conversation.id}>
                    {pendingDeleteId === conversation.id ? (
                      <div className="sidebar-delete-confirmation" role="group" aria-label={`Confirm deletion of ${conversation.title}`}>
                        <span>Delete this conversation?</span>
                        <button
                          className="delete-cancel"
                          type="button"
                          onClick={() => setPendingDeleteId(null)}
                        >
                          Cancel
                        </button>
                        <button
                          className="delete-confirm"
                          type="button"
                          aria-label={`Confirm deletion of ${conversation.title}`}
                          onClick={() => deleteConversation(conversation)}
                        >
                          Delete
                        </button>
                      </div>
                    ) : (
                      <>
                        <button
                          className={`recent-question ${activeConversationId === conversation.id ? 'is-active' : ''}`}
                          type="button"
                          onClick={() => openConversation(conversation)}
                          title={conversation.title}
                        >
                          {conversation.title}
                        </button>
                        <button
                          className="delete-conversation"
                          type="button"
                          aria-label={`Delete conversation: ${conversation.title}`}
                          title="Delete conversation"
                          onClick={() => setPendingDeleteId(conversation.id)}
                        >
                          <Icon name="trash" size={15} />
                        </button>
                      </>
                    )}
                  </div>
                ))}
              {conversations.length === 0 && (
                <p className="sidebar-empty">Your saved conversations will appear here.</p>
              )}
            </div>
          </section>
          <p className="history-storage-note">Saved only in this browser.</p>
        </aside>
        {sidebarOpen && (
          <button
            className="sidebar-backdrop"
            type="button"
            aria-label="Close sidebar"
            onClick={() => setSidebarOpen(false)}
          />
        )}
        <div className="app-main">
          <header className="topbar">
            <button
              className="icon-button sidebar-toggle"
              type="button"
              onClick={() => setSidebarOpen((open) => !open)}
              aria-label={sidebarOpen ? 'Close sidebar' : 'Open sidebar'}
              aria-expanded={sidebarOpen}
            >
              <Icon name={sidebarOpen ? 'x' : 'menu'} size={19} />
            </button>
            <a className="brand topbar-brand" href="/" aria-label="PakRights - Know your rights!" onClick={(event) => { event.preventDefault(); startNewQuestion(); }}>
              <img className="brand-logo" src="/pakrights-logo.png" alt="" />
              <span className="brand-copy"><strong>PakRights</strong><small>Know your rights!</small></span>
            </a>
            <nav className="topbar-nav" aria-label="Main navigation">
              <button className={!isConversation ? 'topbar-link is-active' : 'topbar-link'} type="button" onClick={navigateToAsk}>
                Ask
              </button>
              <button className="topbar-link" type="button" onClick={navigateToTopics}>
                Topics
              </button>
              <a className="topbar-link" href={PAKISTAN_CODE_URL} target="_blank" rel="noreferrer">
                Pakistan Code
              </a>
            </nav>
            <div className="topbar-actions">
              <button
                className="icon-button theme-toggle-button"
                type="button"
                onClick={toggleTheme}
                aria-label={`Switch to ${theme === 'light' ? 'dark' : 'light'} mode`}
              >
                <Icon name={theme === 'light' ? 'moon' : 'sun'} />
              </button>
            </div>
          </header>
          {historyError && <p className="history-notice" role="status">{historyError}</p>}

      {!isConversation ? (
        <main className="home-page">
          <section id="ask" className="welcome-view">
            <div className="hero-badge"><span className="status-dot" /> Independent legal information</div>
            <section className="welcome-content" aria-labelledby="welcome-title">
              <h1 id="welcome-title">Hello, Pakistan</h1>
              <p className="urdu-greeting" lang="ur" dir="rtl">السلام علیکم، پاکستان</p>
              <p className="welcome-description">
                Ask about Pakistani laws and your rights. Get a clear explanation with citations from legal sources.
              </p>
              <QuestionComposer
                value={welcomeQuestion}
                onChange={setWelcomeQuestion}
                onSubmit={askQuestion}
                loading={!historyReady}
                jurisdiction={jurisdiction}
                onJurisdictionChange={(value) => {
                  setJurisdiction(value);
                  setJurisdictionError('');
                }}
                jurisdictionError={jurisdictionError}
              />
              <div className="example-section">
                <p className="example-label"><Icon name="info" size={14} /> Try asking</p>
                <div className="example-list">
                  {EXAMPLE_QUESTIONS.map((question) => (
                    <button
                      className="example-question"
                      type="button"
                      key={question}
                      onClick={() => askQuestion(question)}
                      disabled={!historyReady || !jurisdiction}
                    >
                      {question}
                    </button>
                  ))}
                </div>
              </div>
              <div className="scope-note">
                <Icon name="shield" size={16} />
                <p>Federal, Punjab, Sindh, Khyber Pakhtunkhwa, and Balochistan laws are indexed. Answers will identify when jurisdiction-specific sources are unavailable.</p>
              </div>
            </section>
            <p className="welcome-disclaimer"><Icon name="info" size={15} />{DISCLAIMER}</p>
          </section>

          <section className="topic-section" id="topics" aria-labelledby="topics-title">
            <div className="section-heading">
              <h2 id="topics-title">Browse by topic</h2>
              <span lang="ur" dir="rtl">موضوعات</span>
            </div>
            <div className="topic-grid">
              {TOPIC_CARDS.map((topic) => (
                <article className="topic-card" key={topic.title}>
                  <div className="topic-card-heading">
                    <span className="topic-icon"><Icon name={topic.icon} size={17} /></span>
                    <h3>{topic.title}</h3>
                  </div>
                  <div className="topic-card-questions">
                    {topic.questions.map((question) => (
                      <button
                        className="topic-question"
                        type="button"
                        key={question}
                        onClick={() => chooseTopicQuestion(question)}
                      >
                        <span aria-hidden="true">↳</span>{question}
                      </button>
                    ))}
                  </div>
                </article>
              ))}
            </div>
          </section>

          <section className="official-source-section" id="sources" aria-labelledby="official-source-title">
            <div className="section-heading">
              <h2 id="official-source-title">Go straight to the law</h2>
              <span lang="ur" dir="rtl">قانون</span>
            </div>
            <a className="official-source-card" href={PAKISTAN_CODE_URL} target="_blank" rel="noreferrer">
              <span className="official-source-copy">
                <strong>Pakistan Code</strong>
                <span>Browse federal legislation at the official source</span>
              </span>
              <Icon name="arrowUpRight" size={17} />
            </a>
            <p className="official-source-note">
              PakRights’ indexed copies are marked as under review; verify currentness against official publications.
            </p>
          </section>

          <footer className="home-footer">
            Independent legal information · Not affiliated with the Government of Pakistan
          </footer>
        </main>
      ) : (
        <main className="conversation-view">
          <div className={`conversation-layout ${latestSourcedTurn ? 'has-sources' : ''}`}>
          <div className="conversation-column">
            <div className="conversation-intro">
              <p className="conversation-label">Legal information assistant</p>
            </div>
            {turns.map((turn, index) => (
              <article
                className="conversation-turn"
                key={turn.id}
                data-turn-id={turn.id}
                id={`turn-${turn.id}`}
                ref={(element) => {
                  if (element) turnRefs.current[turn.id] = element;
                  if (index === turns.length - 1) latestTurnRef.current = element;
                }}
              >
                <div className="user-question">
                  <span className="user-avatar" aria-hidden="true"><Icon name="user" size={15} /></span>
                  <div className="user-question-copy">
                    <span>
                      Jurisdiction: {turn.jurisdiction === 'unsure' ? 'Not sure / compare' : turn.jurisdiction || 'Not recorded'}
                    </span>
                    <p>{turn.question}</p>
                  </div>
                </div>
                {turn.status === 'loading' ? (
                  <div className="answer-loading" role="status" aria-live="polite">
                    <span className="loading-mark"><Icon name="shield" size={18} /></span>
                    <span className="loading-dots"><i /><i /><i /></span>
                    <span>Reviewing relevant legal sources…</span>
                  </div>
                ) : turn.status === 'error' ? (
                  <div className="answer-error" role="alert">
                    <strong>We couldn’t complete that request.</strong>
                    <p>{turn.error}</p>
                    <button
                      className="text-button"
                      type="button"
                      onClick={() => askQuestion(turn.question, turn.jurisdiction)}
                    >
                      Try again
                    </button>
                  </div>
                ) : (
                  <div className="answer-section">
                    <div className="answer-heading">
                      <span className="answer-mark"><Icon name="shield" size={18} /></span>
                      <span>PakRights</span>
                    </div>
                    <div className="answer-body">
                      <FormattedAnswer
                        answer={turn.answer}
                        sources={turn.sources}
                        citations={turn.citations}
                        onOpenSource={setSelectedSource}
                      />
                    </div>

                    {turn.sources.length > 0 && turn.id !== (latestSourcedTurn && latestSourcedTurn.id) && (
                      <section className="sources-section" aria-label="Retrieved legal sources">
                        <div className="sources-heading">
                          <h3>Sources</h3>
                          <span>{turn.sources.length} from the legal database</span>
                        </div>
                        <div className="source-list">
                          {turn.sources.map((source) => {
                            const cited = turn.citations.includes(source.provision_id);
                            return (
                              <button
                                type="button"
                                className="source-row"
                                key={`${turn.id}-${source.provision_id}`}
                                onClick={() => setSelectedSource(source)}
                              >
                                <span className="source-row-marker">{cited ? 'Cited' : 'Source'}</span>
                                <span className="source-row-copy">
                                  <strong>{source.heading || source.provision_id}</strong>
                                  <span>{source.document_title || 'Legal document'}{source.institution ? ` · ${source.institution}` : ''}</span>
                                </span>
                                <Icon name="arrow" size={16} />
                              </button>
                            );
                          })}
                        </div>
                      </section>
                    )}

                    <div className="answer-actions">
                      <button className="answer-action" type="button" onClick={() => copyAnswer(turn)}>
                        <Icon name="copy" size={16} />
                        {copiedTurn === turn.id ? 'Copied' : 'Copy answer'}
                      </button>
                      {turn.citations.length > 0 && (
                        <span className="citation-count">
                          {turn.citations.length} {turn.citations.length === 1 ? 'citation' : 'citations'}
                        </span>
                      )}
                    </div>
                    {copyError && <p className="copy-error" role="status">{copyError}</p>}
                    <p className="answer-disclaimer">{turn.disclaimer || DISCLAIMER}</p>
                  </div>
                )}
              </article>
            ))}

          </div>
          {latestSourcedTurn && (
            <SourceReferences turn={latestSourcedTurn} onOpenSource={setSelectedSource} />
          )}
          <div className="conversation-composer-wrap">
            <QuestionComposer
              value={followupQuestion}
              onChange={setFollowupQuestion}
              onSubmit={askQuestion}
              loading={turns.some((turn) => turn.status === 'loading')}
              jurisdiction={jurisdiction}
              onJurisdictionChange={(value) => {
                setJurisdiction(value);
                setJurisdictionError('');
              }}
              jurisdictionError={jurisdictionError}
              variant="conversation"
            />
            <p className="composer-footnote">Each question is answered using the indexed legal sources.</p>
          </div>
          </div>
        </main>
      )}

        </div>
      </div>
      <SourcePanel source={selectedSource} onClose={closeSourcePanel} />
    </div>
  );
}
