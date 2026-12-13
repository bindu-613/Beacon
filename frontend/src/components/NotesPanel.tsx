import { useState, type FormEvent } from 'react';

import { useAddNote } from '../api/hooks';
import { NOTE_TYPES, type Note, type NoteType } from '../api/types';
import { toErrorInfo, type ErrorInfo } from '../lib/errors';
import { ErrorNote } from './Badges';
import { label, timeAgo } from '../lib/format';

interface Props {
  incidentId: string;
  notes: Note[];
}

export default function NotesPanel({ incidentId, notes }: Props) {
  const addNote = useAddNote(incidentId);
  const [body, setBody] = useState('');
  const [author, setAuthor] = useState('');
  const [noteType, setNoteType] = useState<NoteType>('comment');
  const [error, setError] = useState<ErrorInfo | null>(null);

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);

    addNote.mutate(
      { body: body.trim(), author: author.trim(), note_type: noteType },
      {
        onSuccess: () => {
          setBody('');
          setNoteType('comment');
        },
        onError: (mutationError) => {
          setError(toErrorInfo(mutationError, 'Could not add note'));
        },
      },
    );
  }

  return (
    <section className="card">
      <header className="card-head">
        <h2>Timeline</h2>
        <span className="muted" data-testid="note-count">{notes.length} note{notes.length === 1 ? '' : 's'}</span>
      </header>

      {notes.length === 0 ? (
        <p className="muted">No notes yet. Add the first update below.</p>
      ) : (
        <ol className="timeline">
          {notes.map((note) => (
            <li key={note.id} className={`timeline-item note-${note.note_type}`} data-testid="timeline-note">
              <div className="timeline-meta">
                <strong>{note.author}</strong>
                <span className={`pill subtle`}>{label(note.note_type)}</span>
                <span className="muted">{timeAgo(note.created_at)}</span>
              </div>
              <p className="timeline-body">{note.body}</p>
            </li>
          ))}
        </ol>
      )}

      <form className="note-form" onSubmit={onSubmit}>
        <textarea
          data-testid="note-body"
          aria-label="Note"
          required
          rows={3}
          maxLength={20000}
          placeholder="What did you just find out?"
          value={body}
          onChange={(event) => setBody(event.target.value)}
        />
        <div className="note-form-row">
          <label className="field">
            <span>Author</span>
            <input
              data-testid="note-author"
              required
              maxLength={120}
              value={author}
              onChange={(event) => setAuthor(event.target.value)}
              placeholder="your.name"
            />
          </label>
          <label className="field">
            <span>Type</span>
            <select
              data-testid="note-type"
              value={noteType}
              onChange={(event) => setNoteType(event.target.value as NoteType)}
            >
              {NOTE_TYPES.map((value) => (
                <option key={value} value={value}>
                  {label(value)}
                </option>
              ))}
            </select>
          </label>
          <button className="button primary" type="submit" data-testid="note-submit" disabled={addNote.isPending}>
            {addNote.isPending ? 'Adding…' : 'Add note'}
          </button>
        </div>
        {error && <ErrorNote {...error} />}
      </form>
    </section>
  );
}
