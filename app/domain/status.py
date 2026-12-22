"""The states a document moves through."""

QUEUED = "queued"              # uploaded, waiting to be read
PROCESSING = "processing"      # being read
NEEDS_REVIEW = "needs_review"  # a person must look at it
APPROVED = "approved"          # ready to export
REJECTED = "rejected"          # a person decided not to use it (e.g. a duplicate)
FAILED = "failed"              # could not be read; see failure_reason

ALL = (QUEUED, PROCESSING, NEEDS_REVIEW, APPROVED, REJECTED, FAILED)
