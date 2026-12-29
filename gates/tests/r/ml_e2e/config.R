## Fixture settings ####
cfg <- list(
  units = "units.csv",
  example = "example.csv",
  threshold = 10,
  seed = 4242L,
  tuning = "none",
  uncertainty = list(
    method = "paired_bootstrap", statistic = "improvement_over_baseline",
    level = 0.95, unit = "group", replicates = 200L, seed = 4242L, use = "report_only"
  )
)
