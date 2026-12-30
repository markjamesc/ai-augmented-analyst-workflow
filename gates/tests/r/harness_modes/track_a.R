## Load and split in SQL ####
read_frame <- function(db, cfg) {
  sql <- readr::read_file(cfg$sql)
  DBI::dbGetQuery(db, sql) %>% janitor::clean_names()
}

## Model ####
# Use the closed form to check the independent QR fit on the other track.
fit_score <- function(training) {
  slope <- stats::cov(training$x1, training$y) / stats::var(training$x1)
  intercept <- mean(training$y) - slope * mean(training$x1)
  function(data) intercept + slope * data$x1
}
