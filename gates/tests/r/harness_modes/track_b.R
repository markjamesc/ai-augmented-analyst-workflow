## Load and derive ####
read_frame <- function(db, cfg) {
  units <- DBI::dbReadTable(db, cfg$table) %>% janitor::clean_names()
  out <- units %>%
    dplyr::arrange(time_value) %>%
    dplyr::mutate(partition = dplyr::case_when(
      time_value <= cfg$train_end ~ "train",
      time_value <= cfg$valid_end ~ "validation",
      TRUE ~ "test"
    ))
  stopifnot(nrow(out) == nrow(units))
  out
}

## Model ####
fit_score <- function(training) {
  fit <- parsnip::linear_reg(engine = "lm") %>%
    parsnip::fit(y ~ x1, data = training)
  function(data) predict(fit, data)$.pred
}
