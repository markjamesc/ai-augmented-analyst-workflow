## Load ####
load_units <- function(cfg) {
  units <- readr::read_csv(
    cfg$units,
    col_types = readr::cols(
      row_id = readr::col_character(), time_value = readr::col_date(),
      group_id = readr::col_character(), partition = readr::col_character(),
      x1 = readr::col_double(), y = readr::col_double()
    )
  ) %>% janitor::clean_names()

  stopifnot(nrow(units) == 120L, !anyNA(units), nrow(janitor::get_dupes(units, row_id)) == 0L)
  units
}

## Derive ####
derive_frame <- function(units) {
  # Keep split membership out of the predictors.
  frame <- units %>%
    dplyr::select(row_id, time_value, group_id, x1, y) %>%
    dplyr::arrange(time_value)
  stopifnot(nrow(frame) == nrow(units))
  frame
}

## Model ####
bootstrap <- function(run, settings) {
  # Resample whole groups, keeping each outcome paired with both predictions.
  groups <- run$scored %>% dplyr::group_split(group_id)
  set.seed(settings$seed)
  improvement <- purrr::map_dbl(seq_len(settings$replicates), function(i) {
    draw <- sample(groups, length(groups), replace = TRUE) %>% purrr::list_rbind()
    yardstick::rmse_vec(draw$y, draw$.pred_baseline) - yardstick::rmse_vec(draw$y, draw$.pred)
  })
  tail_mass <- (1 - settings$level) / 2
  report <- c(settings, list(
    estimate = run$metrics$baseline$rmse - run$metrics$model$rmse,
    lower = unname(quantile(improvement, tail_mass, type = 7)),
    upper = unname(quantile(improvement, 1 - tail_mass, type = 7))
  ))
  list(report = report, draws = tibble::tibble(replicate = seq_along(improvement), improvement = improvement))
}

## Deliver ####
write_evidence <- function(cfg, score_run) {
  units <- load_units(cfg)
  manifest <- units %>% dplyr::select(row_id, partition, time_value, group_id)
  frame <- derive_frame(units)
  readr::write_csv(manifest, "split_manifest.csv")
  readr::write_csv(frame, "modeling_frame.csv")

  # A fresh state and fit for each run prevent reuse of the test evaluation.
  runs <- purrr::map(c("", "_rerun"), function(suffix) {
    run <- score_run(frame, manifest, cfg)
    ml_usage_write(run$state, paste0("usage_log", suffix, ".csv"))
    run$scored %>%
      dplyr::select(row_id, .pred, .pred_baseline) %>%
      readr::write_csv(paste0("predictions", suffix, ".csv"))
    jsonlite::write_json(run$metrics, paste0("metrics", suffix, ".json"), auto_unbox = TRUE, digits = NA)
    run
  })
  run <- runs[[1]]
  stopifnot(identical(run$scored, runs[[2]]$scored))
  saveRDS(run$fit, "fit.rds")
  interval <- bootstrap(run, cfg$uncertainty)
  readr::write_csv(interval$draws, "uncertainty_draws.csv")
  jsonlite::write_json(interval$report, "uncertainty.json", auto_unbox = TRUE, digits = NA)

  if (file.exists(cfg$example)) {
    example <- readr::read_csv(
      cfg$example, col_types = readr::cols(
        row_id = readr::col_character(), x1 = readr::col_double(), amount = readr::col_double()
      )
    ) %>% janitor::clean_names()
    stopifnot(nrow(example) == 1L, !anyNA(example))
    examples <- example %>% dplyr::mutate(.pred = predict(run$fit, example)$.pred)
    purrr::iwalk(list(scores = run$scored, fixture = examples), function(rows, name) {
      rows %>%
        dplyr::transmute(row_id, .pred, action = dplyr::if_else(.pred > cfg$threshold, "expand", "hold")) %>%
        readr::write_csv(paste0(name, ".csv"))
    })
  }
}
