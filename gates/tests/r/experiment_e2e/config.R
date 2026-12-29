cfg <- list(
  source = "units.csv", summary = "experiment.csv", result = "result.csv",
  unequal = "unequal.csv", unequal_result = "srm.csv",
  example = "example.csv", example_result = "example_result.csv",
  measures = c("purchase", "refund", "prior"), arms = c("control", "treatment"),
  primary = "purchase", guardrail = "refund", covariate = "prior", level = 0.95, bar = 0, digits = 12
)
