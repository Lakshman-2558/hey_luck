import React, { useState } from "react";
import { Archive, ArchiveRestore, Check, MessageSquare, Pencil, Plus, Trash2, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import type { SessionSummary } from "@/types/assistant";

interface SessionsDrawerProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  activeSessions: SessionSummary[];
  archivedSessions: SessionSummary[];
  currentSessionId: string | null;
  loading: boolean;
  onSelectSession: (sessionId: string, archived: boolean) => void;
  onNewSession: () => void;
  onRenameSession: (sessionId: string, title: string) => void;
  onArchiveSession: (sessionId: string) => void;
  onUnarchiveSession: (sessionId: string) => void;
  onDeleteSession: (sessionId: string) => void;
}

export const SessionsDrawer: React.FC<SessionsDrawerProps> = ({
  open,
  onOpenChange,
  activeSessions,
  archivedSessions,
  currentSessionId,
  loading,
  onSelectSession,
  onNewSession,
  onRenameSession,
  onArchiveSession,
  onUnarchiveSession,
  onDeleteSession,
}) => {
  const [tab, setTab] = useState<"active" | "archived">("active");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");

  const items = tab === "active" ? activeSessions : archivedSessions;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <div className="flex items-center justify-between pr-6">
            <div>
              <DialogTitle>Conversations</DialogTitle>
              <DialogDescription>
                Resume, rename, archive, or start a new persistent conversation session.
              </DialogDescription>
            </div>
            <Button
              size="sm"
              onClick={() => {
                onNewSession();
                onOpenChange(false);
              }}
            >
              <Plus className="h-3.5 w-3.5" />
              New Chat
            </Button>
          </div>
        </DialogHeader>

        <div className="mb-3 flex gap-2">
          <Button
            variant={tab === "active" ? "default" : "secondary"}
            size="sm"
            onClick={() => setTab("active")}
          >
            Active ({activeSessions.length})
          </Button>
          <Button
            variant={tab === "archived" ? "default" : "secondary"}
            size="sm"
            onClick={() => setTab("archived")}
          >
            Archived ({archivedSessions.length})
          </Button>
        </div>

        <div className="max-h-[360px] space-y-2 overflow-y-auto pr-1">
          {loading ? (
            <div className="py-10 text-center text-xs text-slate-400">Loading sessions…</div>
          ) : items.length === 0 ? (
            <div className="py-10 text-center text-xs text-slate-400">
              No {tab} conversations found.
            </div>
          ) : (
            items.map((s) => {
              const isCurrent = s.session_id === currentSessionId;
              const isEditing = editingId === s.session_id;
              return (
                <div
                  key={s.session_id}
                  className={`flex items-center justify-between gap-2 rounded-xl border px-3 py-2.5 transition-colors ${
                    isCurrent
                      ? "border-white/[0.16] bg-white/[0.07]"
                      : "border-white/[0.08] bg-white/[0.02] hover:border-white/[0.14]"
                  }`}
                >
                  <div className="min-w-0 flex-1">
                    {isEditing ? (
                      <div className="flex items-center gap-1.5">
                        <input
                          value={editTitle}
                          onChange={(e) => setEditTitle(e.target.value)}
                          className="h-7 flex-1 rounded-lg border border-white/[0.16] bg-[#09090b] px-2 text-xs text-zinc-100 focus:outline-none"
                          autoFocus
                        />
                        <Button
                          size="icon-sm"
                          onClick={() => {
                            if (editTitle.trim()) {
                              onRenameSession(s.session_id, editTitle.trim());
                            }
                            setEditingId(null);
                          }}
                        >
                          <Check className="h-3.5 w-3.5" />
                        </Button>
                        <Button size="icon-sm" variant="ghost" onClick={() => setEditingId(null)}>
                          <X className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        onClick={() => {
                          onSelectSession(s.session_id, tab === "archived");
                          onOpenChange(false);
                        }}
                        className="flex w-full items-center gap-2 text-left"
                      >
                        <MessageSquare className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
                        <span className="truncate text-xs font-medium text-zinc-100">
                          {s.title || s.session_id}
                        </span>
                        {isCurrent && <Badge variant="emerald">Active</Badge>}
                      </button>
                    )}
                  </div>

                  {!isEditing && (
                    <div className="flex shrink-0 items-center gap-1">
                      <Button
                        size="icon-sm"
                        variant="ghost"
                        title="Rename"
                        onClick={() => {
                          setEditingId(s.session_id);
                          setEditTitle(s.title || "");
                        }}
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </Button>
                      {tab === "active" ? (
                        <Button
                          size="icon-sm"
                          variant="ghost"
                          title="Archive"
                          onClick={() => onArchiveSession(s.session_id)}
                        >
                          <Archive className="h-3.5 w-3.5" />
                        </Button>
                      ) : (
                        <Button
                          size="icon-sm"
                          variant="ghost"
                          title="Restore"
                          onClick={() => onUnarchiveSession(s.session_id)}
                        >
                          <ArchiveRestore className="h-3.5 w-3.5" />
                        </Button>
                      )}
                      <Button
                        size="icon-sm"
                        variant="ghost"
                        title="Delete permanently"
                        onClick={() => onDeleteSession(s.session_id)}
                        className="hover:text-rose-400"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
};
