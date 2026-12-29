## Builder A uses a recipe fitted inside the workflow ####
source("ml_usage_log.R")
source("config.R")
source("model.R")

fit_workflow <- function(train) {
  recipe <- recipes::recipe(y ~ x1, data = train)
  model <- parsnip::linear_reg() %>% parsnip::set_engine("lm")
  workflows::workflow() %>%
    workflows::add_recipe(recipe) %>%
    workflows::add_model(model) %>%
    generics::fit(data = train)
}

score_workflow <- function(frame, manifest, cfg) {
  set.seed(cfg$seed)
  state <- ml_usage_new(manifest, cfg$tuning)
  train <- ml_rows(state, frame, "fit", "model_fit")
  fit <- fit_workflow(train)
  validation <- ml_rows(state, frame, "validate", "validation_eval")
  stopifnot(all(is.finite(predict(fit, validation)$.pred)))

  # Compare both predictors on exactly the same held-out rows.
  test <- ml_rows(state, frame, "test", "final_test_eval")
  scored <- test %>%
    dplyr::mutate(.pred = predict(fit, test)$.pred, .pred_baseline = mean(train$y))
  stopifnot(nrow(scored) == 24L, !anyNA(scored))
  metrics <- list(
    partition = "test", n = nrow(scored), primary = "rmse",
    model = list(rmse = yardstick::rmse_vec(scored$y, scored$.pred)),
    baseline = list(kind = "train_mean", rmse = yardstick::rmse_vec(scored$y, scored$.pred_baseline))
  )
  list(state = state, fit = fit, scored = scored, metrics = metrics)
}

write_evidence(cfg, score_workflow)
