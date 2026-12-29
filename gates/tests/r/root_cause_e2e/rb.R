suppressPackageStartupMessages(library(tidyverse))
source("config.R")

## Load and derive ####
read_events <- function(file) {
  raw <- read_csv(file, col_types = cols_only(
    bucket = col_date(), converted = col_integer(), id = col_integer(),
    channel = col_character(), device = col_character()
  )) %>% janitor::clean_names()
  stopifnot(!anyDuplicated(raw$id), !anyNA(raw$bucket), !anyNA(raw$id))
  events <- raw %>%
    mutate(known = !is.na(converted), success = coalesce(converted, 0L))
  stopifnot(nrow(events) == nrow(raw))
  events
}

## Group ####
census <- function(events, end) {
  calendar <- tibble(bucket = seq.Date(as.Date(cfg$start), as.Date(end), by = "day")) %>%
    mutate(period = case_when(bucket >= as.Date(cfg$comparison) ~ "comparison",
                              bucket >= as.Date(cfg$baseline) ~ "baseline", TRUE ~ "check"))
  stopifnot(nrow(anti_join(events, calendar, join_by(bucket))) == 0)
  calendar %>%
    left_join(events, join_by(bucket)) %>%
    summarise(records = sum(!is.na(id)), denominator = sum(known, na.rm = TRUE),
              numerator = sum(success, na.rm = TRUE), unknown = records - denominator,
              .by = c(period, bucket))
}

changes <- function(events, keys) {
  # Work in long form and remove the centered weight change from each raw delta.
  cells <- events %>%
    filter(bucket >= as.Date(cfg$baseline)) %>%
    mutate(after = bucket >= as.Date(cfg$comparison), all = "all") %>%
    pivot_longer(all_of(c(keys, "all")), names_to = "dimension", values_to = "value") %>%
    summarise(n = sum(success), d = sum(known), .by = c(dimension, value, after)) %>%
    mutate(w = d / sum(d), r = n / d, overall = sum(n) / sum(d), .by = c(dimension, after))
  stopifnot(all(between(cells$r, 0, 1)), !anyNA(cells))
  cells %>%
    summarise(baseline_numerator = n[!after], baseline_denominator = d[!after],
              comparison_numerator = n[after], comparison_denominator = d[after],
              shift = w[after] - w[!after],
              contribution = w[after] * r[after] - w[!after] * r[!after] - shift * mean(overall),
              mix_effect = shift * mean(r - overall), rate_effect = contribution - mix_effect,
              .by = c(dimension, value)) %>%
    select(-shift) %>%
    mutate(status = "locked", across(c(contribution, mix_effect, rate_effect), ~ round(.x, cfg$digits)))
}

## Deliver ####
events <- read_events(cfg$sessions)
results <- changes(events, cfg$groups)
stopifnot(nrow(results) == 5, !anyNA(results))
write_csv(results, cfg$result)
write_csv(census(events, cfg$end), cfg$coverage)
write_csv(changes(read_events(cfg$example), "device"), cfg$example_result)
write_csv(census(read_events(cfg$gap), cfg$gap_end), cfg$gap_result)
