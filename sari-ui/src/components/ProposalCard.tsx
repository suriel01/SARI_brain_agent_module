import { useEffect, useState } from 'react';
import { ShieldAlert, Check, X } from 'lucide-react';

/** A physical action proposed by the chat or the LLM (Phase E). Nothing ran yet. */
export interface ActionProposal {
  id: string;
  tool: string;
  args: Record<string, unknown>;
  origin: string;
  requested_by: string;
  created_at: number;
  expires_at: number;
  status: string;
}

export type ProposalOutcome =
  | { state: 'pending' }
  | { state: 'busy' }
  | { state: 'confirmed'; ok: boolean; message: string }
  | { state: 'rejected' }
  | { state: 'closed'; message: string };

interface ProposalCardProps {
  proposal: ActionProposal;
  outcome: ProposalOutcome;
  canDecide: boolean;
  language: 'es' | 'en';
  onConfirm: () => void;
  onReject: () => void;
}

const ACTION_NAMES: Record<string, { es: string; en: string }> = {
  activate_siren: { es: 'Activar la sirena', en: 'Activate the siren' },
  deactivate_siren: { es: 'Desactivar la sirena', en: 'Deactivate the siren' },
  lock_gates: { es: 'Bloquear los accesos', en: 'Lock the gates' },
  unlock_gates: { es: 'Abrir los accesos', en: 'Unlock the gates' },
};

/** The action and the arguments the human is confirming, e.g. "Activar la sirena (45 s)". */
function actionLabel(language: 'es' | 'en', tool: string, args: Record<string, unknown>): string {
  const name = ACTION_NAMES[tool]?.[language] ?? tool;
  const duration = args?.duration_seconds;
  return typeof duration === 'number' ? `${name} (${duration} s)` : name;
}

const TEXT = {
  es: {
    title: 'Acción propuesta — requiere tu confirmación',
    action: (tool: string, args: Record<string, unknown>) => actionLabel('es', tool, args),
    expiresIn: (s: number) => `Expira en ${s} s`,
    expired: 'Expiró: no se ejecutó nada.',
    confirm: 'Confirmar con PIN',
    reject: 'Rechazar',
    noPermission: 'Necesitas permiso de hardware para decidir.',
    confirmedOk: 'Confirmada y ejecutada.',
    confirmedFailed: (m: string) => `Confirmada, pero no pudo completarse: ${m}`,
    rejected: 'Rechazada: no se ejecutó nada.',
  },
  en: {
    title: 'Proposed action — needs your confirmation',
    action: (tool: string, args: Record<string, unknown>) => actionLabel('en', tool, args),
    expiresIn: (s: number) => `Expires in ${s} s`,
    expired: 'Expired: nothing was executed.',
    confirm: 'Confirm with PIN',
    reject: 'Reject',
    noPermission: 'Hardware permission is required to decide.',
    confirmedOk: 'Confirmed and executed.',
    confirmedFailed: (m: string) => `Confirmed, but it could not be completed: ${m}`,
    rejected: 'Rejected: nothing was executed.',
  },
};

/** Presentational: the container (ChatPanel) owns the API calls and the PIN prompt. */
export default function ProposalCard({ proposal, outcome, canDecide, language, onConfirm, onReject }: ProposalCardProps) {
  const text = TEXT[language];
  const [now, setNow] = useState(() => Date.now() / 1000);
  // Local deadline from the proposal's TTL, so a skewed browser clock does not hide the buttons.
  // The server still decides expiry and answers 410 once it has passed.
  const [deadline] = useState(() => Date.now() / 1000 + (proposal.expires_at - proposal.created_at));

  useEffect(() => {
    if (outcome.state !== 'pending') return;
    const timer = window.setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => window.clearInterval(timer);
  }, [outcome.state]);

  const secondsLeft = Math.max(0, Math.ceil(deadline - now));
  const open = outcome.state === 'pending' && secondsLeft > 0;

  let status: string | null = null;
  if (outcome.state === 'confirmed') status = outcome.ok ? text.confirmedOk : text.confirmedFailed(outcome.message);
  else if (outcome.state === 'rejected') status = text.rejected;
  else if (outcome.state === 'closed') status = outcome.message;
  else if (outcome.state === 'pending' && secondsLeft === 0) status = text.expired;

  return (
    <div className="mt-3 rounded-2xl border border-amber-500/40 bg-amber-500/10 p-3.5 text-xs" data-proposal-id={proposal.id}>
      <div className="flex items-center justify-between gap-2 font-semibold text-amber-600 dark:text-amber-400">
        <span className="flex items-center gap-1.5">
          <ShieldAlert size={14} /> {text.title}
        </span>
        <span className="font-mono text-[10px] text-zinc-500">ID {proposal.id.slice(0, 8)}</span>
      </div>
      <p className="mt-1.5 font-medium text-zinc-800 dark:text-zinc-200">{text.action(proposal.tool, proposal.args)}</p>

      {status ? (
        <p className="mt-2 text-zinc-700 dark:text-zinc-300">{status}</p>
      ) : (
        <>
          <p className="mt-1 text-[11px] text-zinc-500">{text.expiresIn(secondsLeft)}</p>
          {canDecide ? (
            <div className="mt-2.5 flex gap-2">
              <button
                type="button"
                onClick={onConfirm}
                disabled={!open}
                className="flex items-center gap-1 rounded-full bg-zinc-900 px-3 py-1.5 font-semibold text-white disabled:opacity-50 dark:bg-white dark:text-zinc-950"
              >
                <Check size={12} /> {text.confirm}
              </button>
              <button
                type="button"
                onClick={onReject}
                disabled={!open}
                className="flex items-center gap-1 rounded-full border border-zinc-300 px-3 py-1.5 font-semibold text-zinc-700 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-300"
              >
                <X size={12} /> {text.reject}
              </button>
            </div>
          ) : (
            <p className="mt-2 text-zinc-500">{text.noPermission}</p>
          )}
        </>
      )}
    </div>
  );
}
