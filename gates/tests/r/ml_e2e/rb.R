## Builder B fits the linear specification directly ####
source("ml_usage_log.R")
source("config.R")
source("model.R")

fit_direct <- function(train) {
  parsnip::linear_reg(engine = "lm") %>%
    parsnip::fit(y ~ x1, data = train)
}

score_direct <- function(frame, manifest, cfg) {
  state <- ml_usage_new(manifest, cfg$tuning)
  set.seed(cfg$seed)
  training <- ml_rows(state, frame, "train", "model_fit")
  fit <- fit_direct(training)
  reference <- mean(training$y)

  # Validate before opening the test partition. No tuning is permitted.
  validation <- ml_rows(state, frame, "check", "validation_eval")
  valid_rmse <- yardstick::rmse_vec(validation$y, predict(fit, validation)$.pred)
  stopifnot(is.finite(valid_rmse))

  holdout <- ml_rows(state, frame, "evaluate", "final_test_eval")
  scores <- predict(fit, holdout)
  scored <- holdout %>% dplyr::mutate(.pred = scores$.pred, .pred_baseline = reference)
  stopifnot(nrow(scored) == nrow(holdout), !anyNA(scored))
  metrics <- list(
    partition = "test", primary = "rmse", n = nrow(holdout),
    model = list(rmse = sqrt(mean((scores$.pred - holdout$y)^2))),
    baseline = list(kind = "train_mean", rmse = sqrt(mean((reference - holdout$y)^2)))
  )
  list(fit = fit, scored = scored, metrics = metrics, state = state)
}

write_evidence(cfg, score_direct)
