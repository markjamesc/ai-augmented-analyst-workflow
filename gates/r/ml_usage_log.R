# ml_usage_log.R: the one sanctioned way for an ML builder to take rows for a modelling step.
# Every step asks ml_rows() for its rows; the helper logs them (step_id, seq, step_kind, row_id), refuses rows the
# locked design does not allow for that step, refuses a second final test evaluation and any step after it.
# The receipt records this file's path and sha256 as usage_helper; the G4c gate compares it with the shipped file.
# Infrastructure only: it decides no modelling choice. Synthetic data only in tests.
# v01e: every package call is namespace-qualified (a masked filter() cannot change it); the allowed ids are taken
# with .env and the frame column with .data, so a modelling column named ids, partition or allowed cannot shadow them;
# manifest and frame ids are checked; returned rows are asserted against the allowed ids; the log is written once.

`%>%` <- dplyr::`%>%`
purrr::walk(c("dplyr", "readr", "tibble"), function(pkg) {
  if (!requireNamespace(pkg, quietly = TRUE)) stop("ml_usage_log.R needs the ", pkg, " package")
})

# ---- CONFIG -----------------------------------------------------------------------------------------------
ML_STEP_PARTITIONS <- list(
  preprocess_fit  = "train",
  feature_select  = "train",
  model_fit       = "train",
  validation_eval = "validation",
  final_test_eval = "test"
)
ML_TUNING_PARTITIONS <- list(
  none           = character(0),
  cv_on_train    = "train",
  validation_set = c("train", "validation")
)
ML_PARTITIONS <- c("train", "validation", "test")
ML_LOG_NAME_PATTERN <- "^usage_log(_rerun)?\\.csv$"

# ---- prepare ----------------------------------------------------------------------------------------------
ml_check_ids <- function(ids, what) {
  ids <- as.character(ids)
  if (anyNA(ids) || any(trimws(ids) == "")) stop(what, " has missing row_id values")
  if (anyDuplicated(ids) > 0) stop(what, " has repeated row_id values")
  ids
}

ml_usage_new <- function(manifest, tuning_method) {
  if (!all(c("row_id", "partition") %in% names(manifest))) stop("manifest needs row_id and partition")
  if (is.factor(tuning_method)) tuning_method <- as.character(tuning_method)   # v01g: a factor indexes by its code
  tuning_method <- if (is.character(tuning_method)) unname(tuning_method) else tuning_method
  if (!(length(tuning_method) == 1 && tuning_method %in% names(ML_TUNING_PARTITIONS))) {
    stop("unknown tuning method: ", tuning_method)
  }
  row_id <- ml_check_ids(manifest[["row_id"]], "manifest")
  partition <- as.character(manifest[["partition"]])
  if (anyNA(partition) || !all(partition %in% ML_PARTITIONS)) stop("manifest has invalid partition values")
  state <- new.env(parent = emptyenv())
  state$manifest <- tibble::tibble(row_id = row_id, partition = partition)
  state$tuning <- ML_TUNING_PARTITIONS[[tuning_method]]
  state$lines <- list()
  state$steps <- character(0)
  state$seq <- 0L
  state$tested <- FALSE
  state$written <- FALSE
  class(state) <- c("ml_usage_state", class(state))
  state
}

# ---- shape ------------------------------------------------------------------------------------------------
ml_rows <- function(state, frame, step_id, step_kind) {
  if (!inherits(state, "ml_usage_state")) stop("state must come from ml_usage_new()")
  if (!(is.character(step_id) && length(step_id) == 1 && !is.na(step_id) && nzchar(step_id))) {
    stop("step_id must be one non-blank string")
  }
  if (!(is.character(step_kind) && length(step_kind) == 1 && !is.na(step_kind))) stop("step_kind must be one string")
  step_id <- as.vector(unname(step_id))        # names or attributes never change dispatch or the state transitions
  step_kind <- as.vector(unname(step_kind))
  allowed <- if (identical(step_kind, "tuning")) state$tuning else ML_STEP_PARTITIONS[[step_kind]]
  if (is.null(allowed)) stop("unknown step_kind: ", step_kind)
  if (state$tested) stop("no step may run after the final test evaluation")
  if (identical(step_kind, "tuning") && length(allowed) == 0) stop("the locked tuning method is none: no tuning step")
  if (step_id %in% state$steps) stop("step_id already used: ", step_id)
  if (!"row_id" %in% names(frame)) stop("frame needs a row_id column")
  ml_check_ids(frame[["row_id"]], "frame")
  ids <- state$manifest %>%
    dplyr::filter(.data$partition %in% .env$allowed) %>%
    dplyr::pull(.data$row_id)
  rows <- frame %>% dplyr::filter(as.character(.data$row_id) %in% .env$ids)
  got <- as.character(rows[["row_id"]])
  if (!all(got %in% ids)) stop("internal: rows outside the allowed partitions")
  state$seq <- state$seq + 1L
  state$steps <- c(state$steps, step_id)
  state$lines[[length(state$lines) + 1]] <- tibble::tibble(
    step_id = step_id, seq = state$seq, step_kind = step_kind, row_id = got
  )
  if (identical(step_kind, "final_test_eval")) state$tested <- TRUE
  rows
}

# ---- publish ----------------------------------------------------------------------------------------------
ml_usage_write <- function(state, path) {
  if (!inherits(state, "ml_usage_state")) stop("state must come from ml_usage_new()")
  if (!grepl(ML_LOG_NAME_PATTERN, basename(path))) stop("the usage log is usage_log.csv or usage_log_rerun.csv")
  if (file.exists(path)) stop("usage log already exists (write-once): ", path)
  if (isTRUE(state$written)) stop("this state's log was already written")
  log <- if (length(state$lines) == 0) {
    tibble::tibble(step_id = character(), seq = integer(), step_kind = character(), row_id = character())
  } else {
    purrr::list_rbind(state$lines)
  }
  readr::write_csv(log, path)
  state$written <- TRUE
  invisible(path)
}
