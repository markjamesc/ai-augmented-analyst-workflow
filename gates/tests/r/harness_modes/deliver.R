## Model and validate ####
score_run <- function(units, cfg) {
  stopifnot(!anyNA(units), !anyDuplicated(units$row_id))
  manifest <- units %>% dplyr::select(row_id, partition, time_value, group_id)
  frame <- units %>% dplyr::select(row_id, time_value, group_id, x1, y)
  state <- ml_usage_new(manifest, "none")
  set.seed(cfg$seed)
  training <- ml_rows(state, frame, "fit", "model_fit")
  score <- fit_score(training)
  reference <- mean(training$y)
  validation <- ml_rows(state, frame, "check", "validation_eval")
  stopifnot(is.finite(yardstick::rmse_vec(validation$y, score(validation))))

  # Open the holdout once and keep predictions paired with the training mean.
  test <- ml_rows(state, frame, "evaluate", "final_test_eval")
  scored <- test %>% dplyr::mutate(.pred = score(test), .pred_baseline = reference)
  stopifnot(nrow(scored) == nrow(test), !anyNA(scored))
  metrics <- list(
    partition = "test", n = nrow(test), primary = "rmse",
    model = list(rmse = yardstick::rmse_vec(scored$y, scored$.pred)),
    baseline = list(kind = "train_mean", rmse = yardstick::rmse_vec(scored$y, scored$.pred_baseline))
  )
  list(scored = scored, metrics = metrics, frame = frame, manifest = manifest, state = state)
}

## Measured decision ####
measured_gain <- function(units, cfg, primary) {
  # Round rates before comparing output from independent serializers.
  gain <- if (primary) sum(units$gain) else round(mean(units$gain), cfg$rate_digits)
  stopifnot(is.finite(gain), primary || dplyr::between(gain, 0, 1))
  tibble::tibble(segment = "all", estimate = gain)
}

## Deliver ####
evidence <- function(run, cfg) {
  interval <- bootstrap(run, cfg$uncertainty)
  log_path <- file.path(tempdir(), "usage_log.csv")
  ml_usage_write(run$state, log_path)
  lift <- interval$report$estimate > 0
  list(
    engine = engine, seed = cfg$seed, feature_list = list("x1"),
    modeling_frame = readr::format_csv(run$frame), split_manifest = readr::format_csv(run$manifest),
    predictions = run$scored %>% dplyr::select(row_id, .pred, .pred_baseline) %>% readr::format_csv(),
    usage_log = readr::read_file(log_path), metrics = run$metrics,
    uncertainty = interval$report, uncertainty_draws = readr::format_csv(interval$draws),
    claims_beats_baseline = lift, lift_supported = lift, fallback_applied = !lift,
    disclosure = if (lift) "" else "No improvement over the baseline.",
    assumptions_status = list(list(id = "scale", status = "held", evidence = "Same units")),
    claim = list(type = "predictive", statement = "Forecast response")
  )
}

if (nzchar(Sys.getenv("HARNESS_FIXTURES"))) {
  packet <- jsonlite::read_json(Sys.getenv("HARNESS_FIXTURES"))
  if (engine == "covariance") readr::read_file(cfg$sql)
  result <- packet$fixtures %>% purrr::set_names(purrr::map_chr(., "id")) %>%
    purrr::imap(function(item, key) {
      data <- item$inputs %>% purrr::map(tibble::as_tibble) %>% purrr::list_rbind()
      if (key == "gain") return(list(rows = measured_gain(data, cfg, primary)))
      score <- fit_score(data)
      list(rows = tibble::tibble(row_id = "probe", .pred = score(tibble::tibble(x1 = 4))))
    })
  output <- file.path(Sys.getenv("HARNESS_FIXTURE_OUT"), "result.json")
} else {
  db <- DBI::dbConnect(RSQLite::SQLite(), cfg$snapshot, flags = RSQLite::SQLITE_RO)
  units <- read_frame(db, cfg)
  DBI::dbDisconnect(db)
  run <- score_run(units, cfg)
  tables <- list(gain = measured_gain(units, cfg, primary))
  if (primary) tables$scores <- run$scored %>% dplyr::select(row_id, .pred)
  result <- list(mode_outputs = tables, model_evidence = evidence(run, cfg))
  output <- Sys.getenv("HARNESS_LIVE_OUT")
}
jsonlite::write_json(result, output, auto_unbox = TRUE, digits = NA)
