suppressPackageStartupMessages(library(tidyverse))
source("config.R")

## Load ####
units <- read_csv(cfg$source, col_types = cols(
  id = col_integer(), arm = col_character(), purchase = col_integer(),
  refund = col_integer(), prior = col_integer()
)) %>% janitor::clean_names()
stopifnot(!anyDuplicated(units$id), !anyNA(units), setequal(units$arm, cfg$arms))

## Group ####
summarize_measure <- function(data, name) {
  data %>%
    summarise(units_assigned = n(), units_excluded = 0L, units_known = n(),
              total = sum(.data[[name]]), sum_squares = sum(.data[[name]]^2), .by = arm) %>%
    mutate(segment = "all", measure = name)
}
counts <- cfg$measures %>% map(~ summarize_measure(units, .x)) %>% list_rbind()
stopifnot(all(counts$total == counts$sum_squares), nrow(counts) == 6)

## Estimate ####
# prop.test subtracts the second group from the first.
estimate_effect <- function(data) {
  ordered <- data %>% arrange(desc(arm))
  stopifnot(identical(ordered$arm, rev(cfg$arms)))
  fit <- prop.test(ordered$total, ordered$units_known, correct = FALSE, conf.level = cfg$level)
  tibble(estimate = -diff(unname(fit$estimate)), lower = fit$conf.int[[1]], upper = fit$conf.int[[2]],
         interval_level = cfg$level, method = "wald_unpooled", status = "locked")
}
results <- function(data) {
  data %>%
    filter(measure != "prior") %>%
    group_by(measure, segment) %>%
    group_modify(~ estimate_effect(.x)) %>%
    ungroup() %>%
    mutate(bar_result = case_when(
      measure != cfg$primary ~ "not_applicable",
      round(lower, cfg$digits) > cfg$bar ~ "win",
      round(upper, cfg$digits) < cfg$bar ~ "loss",
      TRUE ~ "inconclusive"
    ))
}

## Unequal allocation fixture ####
unequal <- read_csv(cfg$unequal, col_types = cols(
  arm = col_character(), amount = col_integer()
)) %>% janitor::clean_names()
stopifnot(!anyNA(unequal), setequal(unequal$arm, cfg$arms))
allocation <- unequal %>%
  rename(purchase = amount) %>%
  summarize_measure(cfg$primary)

## Deliver ####
write_csv(allocation, cfg$unequal_result)
example <- read_csv(cfg$example, col_types = cols(
  arm = col_character(), measure = col_character(), segment = col_character(),
  total = col_integer(), units_known = col_integer(), amount = col_integer()
)) %>% janitor::clean_names()
write_csv(counts, cfg$summary)
write_csv(results(counts), cfg$result)
write_csv(results(example), cfg$example_result)
