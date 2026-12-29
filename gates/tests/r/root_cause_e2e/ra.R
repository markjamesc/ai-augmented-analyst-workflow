suppressPackageStartupMessages(library(tidyverse))
source("config.R")

## Load and derive ####
load_sessions <- function(path) {
  sessions <- read_csv(path, col_types = cols_only(
    id = col_integer(), bucket = col_date(), device = col_character(),
    channel = col_character(), converted = col_integer()
  )) %>% janitor::clean_names()
  stopifnot(!anyDuplicated(sessions$id), !anyNA(sessions$bucket),
            all(between(sessions$bucket, as.Date(cfg$start), as.Date(cfg$end))))
  sessions
}

period_for <- function(bucket) {
  case_when(bucket < as.Date(cfg$baseline) ~ "check",
            bucket < as.Date(cfg$comparison) ~ "baseline", TRUE ~ "comparison")
}

## Group ####
coverage <- function(data, end) {
  # Keep the full calendar so missing dates remain visible.
  data %>%
    summarise(records = n(), unknown = sum(is.na(converted)),
              numerator = sum(converted, na.rm = TRUE),
              denominator = sum(!is.na(converted)), .by = bucket) %>%
    complete(bucket = seq(as.Date(cfg$start), as.Date(end), "day"),
             fill = list(records = 0L, unknown = 0L, numerator = 0L, denominator = 0L)) %>%
    mutate(period = period_for(bucket))
}

group_counts <- function(data, key) {
  data %>%
    mutate(value = .data[[key]]) %>%
    summarise(numerator = sum(converted, na.rm = TRUE),
              denominator = sum(!is.na(converted)), .by = c(value, period)) %>%
    pivot_wider(names_from = period, values_from = c(numerator, denominator),
                names_glue = "{period}_{.value}") %>%
    mutate(dimension = key)
}

decompose <- function(data, groups) {
  paired <- data %>% mutate(period = period_for(bucket), all = "all")
  stopifnot(nrow(paired) == nrow(data))
  wide <- paired %>% filter(period != "check")
  counts <- c(groups, "all") %>% map(~ group_counts(wide, .x)) %>% list_rbind()
  total <- counts %>% filter(dimension == "all")
  stopifnot(!anyNA(counts), nrow(total) == 1)
  midpoint <- (total$baseline_numerator / total$baseline_denominator +
                 total$comparison_numerator / total$comparison_denominator) / 2
  counts %>%
    mutate(w0 = baseline_denominator / total$baseline_denominator,
           w1 = comparison_denominator / total$comparison_denominator,
           r0 = baseline_numerator / baseline_denominator,
           r1 = comparison_numerator / comparison_denominator,
           mix_effect = (w1 - w0) * ((r0 + r1) / 2 - midpoint),
           rate_effect = (w0 + w1) / 2 * (r1 - r0),
           contribution = mix_effect + rate_effect, status = "locked",
           across(c(mix_effect, rate_effect, contribution), ~ round(.x, cfg$digits))) %>%
    select(-w0, -w1, -r0, -r1)
}

## Deliver ####
sessions <- load_sessions(cfg$sessions)
result <- decompose(sessions, cfg$groups)
stopifnot(nrow(result) == 5, !anyNA(result))
write_csv(result, cfg$result)
write_csv(coverage(sessions, cfg$end), cfg$coverage)
write_csv(decompose(load_sessions(cfg$example), "device"), cfg$example_result)
write_csv(coverage(load_sessions(cfg$gap), cfg$gap_end), cfg$gap_result)
