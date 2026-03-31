'use client'

import { type FC } from 'react'
import { Modal } from '@carbon/react'

/** Props for DeleteSessionModal */
interface DeleteSessionModalProps {
  /** Whether the modal is currently visible */
  isOpen: boolean
  /** Callback invoked when the user cancels or closes the modal */
  onClose: () => void
  /** Async callback invoked when the user confirms deletion */
  onDelete: () => Promise<void>
  /** Whether the delete API call is in-flight (disables the confirm button) */
  isDeleting: boolean
}

/**
 * DeleteSessionModal
 *
 * Carbon `Modal` danger dialog for confirming session deletion. Rendered by
 * `SessionItem` in the chat sessions panel.
 *
 * Uses `danger` variant which applies Carbon's red primary button styling.
 * The confirm button is disabled while `isDeleting` is true to prevent
 * double-submission.
 */
const DeleteSessionModal: FC<DeleteSessionModalProps> = ({
  isOpen,
  onClose,
  onDelete,
  isDeleting
}) => (
  <Modal
    open={isOpen}
    onRequestClose={onClose}
    onRequestSubmit={onDelete}
    modalHeading="Confirm deletion"
    primaryButtonText={isDeleting ? 'Deleting...' : 'Delete'}
    secondaryButtonText="Cancel"
    danger
    primaryButtonDisabled={isDeleting}
    size="sm"
  >
    <p>
      This will permanently delete the session. This action cannot be undone.
    </p>
  </Modal>
)

export default DeleteSessionModal
