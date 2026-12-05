import { createPortal } from 'react-dom';

const T = {
  bg: '#0e1018', surf: '#161b27', surf2: '#1d2235', border: '#252d3d',
  text: '#e8e6f0', dim: '#8f8da8', red: '#f56565',
};

export default function ConfirmDialog({ message, onConfirm, onCancel, confirmLabel = 'Discard', cancelLabel = 'Keep editing' }) {
  return createPortal(
    <>
      <div
        onClick={onCancel}
        style={{ position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.6)', zIndex: 900 }}
      />
      <div style={{
        position: 'fixed', top: '50%', left: '50%',
        transform: 'translate(-50%, -50%)',
        background: T.surf, border: `1px solid ${T.border}`,
        borderRadius: 10, padding: 24, zIndex: 901,
        width: '100%', maxWidth: 400,
        boxShadow: '0 16px 48px rgba(0,0,0,0.6)',
      }}>
        <p style={{ margin: '0 0 20px', fontSize: 14, color: T.text, lineHeight: 1.6 }}>
          {message}
        </p>
        <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
          <button className="btn-secondary" onClick={onCancel} style={{ fontSize: 13 }}>
            {cancelLabel}
          </button>
          <button
            className="btn-secondary"
            onClick={onConfirm}
            style={{ fontSize: 13, borderColor: T.red, color: T.red }}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </>,
    document.body
  );
}
