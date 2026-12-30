## Synthetic forward split ####
cfg <- list(
  table = "units", sql = "stage4/track_a.sql", snapshot = "input/data.sqlite",
  rate_digits = 8L,
  train_end = "2024-02-06", valid_end = "2024-02-18", seed = 4242L,
  uncertainty = list(
    method = "paired_bootstrap", statistic = "improvement_over_baseline",
    level = 0.95, unit = "group", replicates = 200L, seed = 4242L, use = "report_only"
  )
)
