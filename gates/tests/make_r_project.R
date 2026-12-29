#!/usr/bin/env Rscript
# Build an R-referee-valid five-stage project with the R repo's own test helpers (procedure-gate/tests/test_procedure_gate.R
# lines up to the stage writers, and methodology/tests/fixtures.R), optionally adding extra top-level fields to each stage
# receipt BEFORE its operations ledger is written (so ledger hashes stay current).
# usage: Rscript make_r_project.R <r-repo> <out-dir> [extras.json] [last-stage 1..5]
suppressPackageStartupMessages(library(jsonlite))
a <- commandArgs(trailingOnly = TRUE)
repo_root <- normalizePath(a[[1]], mustWork = TRUE)
out <- a[[2]]
extras <- if (length(a) >= 3 && nzchar(a[[3]]) && file.exists(a[[3]])) fromJSON(a[[3]], simplifyVector = FALSE) else list()
last <- if (length(a) >= 4) as.integer(a[[4]]) else 5L
test <- readLines(file.path(repo_root, "procedure-gate/tests/test_procedure_gate.R"))
stop_at <- grep("^project_root <- tempfile", test)[[1]] - 1L
exprs <- parse(text = test[seq_len(stop_at)])
for (e in exprs) eval(e, globalenv())
dir.create(out, recursive = TRUE, showWarnings = FALSE)
project_root <- normalizePath(out)
add_extras <- function(name) {
  x <- extras[[name]]
  if (name == "stage3_locked_design.json") {
    p <- file.path(project_root, "artifacts", name)
    v <- m_read(p)
    v$methodology$analytical_target$allowed_claim_types <- list("descriptive", "recommendation")
    v$methodology$operational$action_lexicon <- c(v$methodology$operational$action_lexicon, "expand")
    for (key in names(extras$analytical_target)) {
      v$methodology$analytical_target[[key]] <- extras$analytical_target[[key]]
    }
    if ("causal" %in% v$methodology$analytical_target$allowed_claim_types) {
      v$methodology$modules$causal <- list(required = TRUE, rationale = "Selection can bias the group difference.",
                                          plan = "Check assignment before estimating an effect.")
    }
    if ("predictive" %in% v$methodology$analytical_target$allowed_claim_types) {
      v$methodology$modules$predictive <- list(
        required = TRUE, rationale = "Predict future response.", plan = "Compare held-out RMSE with training mean."
      )
    }
    if (identical(x$ml_mode, "A")) {
      v$methodology$receipt_dependencies$model <- list(
        "artifacts/stage4/ml/ra/predictions.csv", "artifacts/stage4/ml/rb/predictions.csv",
        "artifacts/stage4/ml/ra/metrics.json", "artifacts/stage4/ml/rb/metrics.json"
      )
    }
    if (length(extras$premises)) v$methodology$premises <- extras$premises
    t_write(project_root, file.path("artifacts", name), v)
  }
  if (name == "stage4_validation_status.json" && identical(extras$stage3_locked_design.json$ml_mode, "A")) {
    design_path <- file.path(project_root, "artifacts/stage3_locked_design.json")
    design <- m_read(design_path)
    status <- m_read(file.path(project_root, "artifacts", name))
    model_path <- "evidence-v2/model.json"
    model <- list(
      status = "PASS", design_version = design$design_version, fixture_version = design$fixture_version,
      checked_at_utc = format(Sys.time(), "%Y-%m-%dT%H:%M:%SZ", tz = "UTC"),
      design_sha256 = m_hash(design_path),
      dependencies = purrr::map(design$methodology$receipt_dependencies$model, m_file_ref, root = project_root)
    )
    t_write(project_root, model_path, model)
    status$evidence_receipts$model <- m_file_ref(model_path, project_root)
    status$decision_critical_model_required <- TRUE
    status$decision_critical_model_validation <- "PASS"
    t_write(project_root, file.path("artifacts", name), status)
  }
  if (is.null(x)) return(invisible(NULL))
  p <- file.path(project_root, "artifacts", name)
  v <- m_read(p)
  for (k in names(x)) v[[k]] <- x[[k]]
  t_write(project_root, file.path("artifacts", name), v)
}
steps <- list(c("start", "stage1_decision.json"), c("framing", "stage2_framing.json"), c("design", "stage3_locked_design.json"),
  c("execution", "stage4_validation_status.json"), c("finish", "stage5_interpretation_status.json"))
writers <- list(write_stage1, write_stage2, write_stage3, write_stage4, write_stage5)
first <- if (length(a) >= 5) as.integer(a[[5]]) else 1L
for (i in seq.int(first, last)) {
  writers[[i]](project_root)
  add_extras(steps[[i]][[2]])
  dir.create(file.path(project_root, "artifacts/procedure"), recursive = TRUE, showWarnings = FALSE)
  write_json(list(run_id = "GROK-GATES-TEST", current_step = steps[[i]][[1]]), file.path(project_root, "artifacts/procedure/run_state.json"), auto_unbox = TRUE)
  t_operations(project_root, steps[[i]][[1]])
}
cat("OK", project_root, "\n")
