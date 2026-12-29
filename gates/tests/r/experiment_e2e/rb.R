suppressPackageStartupMessages(library(tidyverse))
source("config.R")

## Load ####
records <- read_csv(cfg$source, col_types = cols(
  arm = col_character(), id = col_integer(), prior = col_double(),
  purchase = col_double(), refund = col_double()
)) %>% janitor::clean_names()
stopifnot(n_distinct(records$id) == nrow(records), !anyNA(records))

example <- read_csv(cfg$example, col_types = cols(
  measure = col_character(), segment = col_character(), arm = col_character(),
  units_known = col_integer(), amount = col_integer(), total = col_integer()
)) %>% janitor::clean_names()
stopifnot(!anyNA(example), identical(sort(example$arm), cfg$arms),
          all(example$measure == cfg$primary), all(example$total <= example$units_known))

## Group ####
counts <- records %>%
  pivot_longer(all_of(cfg$measures), names_to = "measure", values_to = "event") %>%
  summarise(units_assigned = n_distinct(id), units_excluded = 0L, units_known = sum(!is.na(event)),
            total = sum(event), sum_squares = sum(event * event), .by = c(arm, measure)) %>%
  mutate(segment = "all")
stopifnot(sum(counts$units_known) == nrow(records) * length(cfg$measures),
          all(counts$measure == cfg$covariate | counts$total <= counts$units_known))

## Estimate ####
# Use separate arm variances for the difference in proportions.
compare_arms <- function(data) {
  data %>%
    filter(measure %in% c(cfg$primary, cfg$guardrail)) %>%
    transmute(measure, segment, arm, rate = total / units_known,
              variance = rate * (1 - rate) / units_known) %>%
    pivot_wider(names_from = arm, values_from = c(rate, variance)) %>%
    transmute(measure, segment, estimate = rate_treatment - rate_control,
              width = qnorm(1 - (1 - cfg$level) / 2) * sqrt(variance_control + variance_treatment),
              lower = estimate - width, upper = estimate + width, interval_level = cfg$level,
              method = "wald_unpooled", status = "locked",
              bar_result = case_when(
                measure != cfg$primary ~ "not_applicable",
                round(upper, cfg$digits) < cfg$bar ~ "loss",
                round(lower, cfg$digits) > cfg$bar ~ "win",
                TRUE ~ "inconclusive"
              )) %>%
    select(-width)
}

## Unequal allocation fixture ####
unequal <- read_csv(cfg$unequal, col_types = cols(
  arm = col_character(), amount = col_integer()
)) %>% janitor::clean_names()
stopifnot(!anyNA(unequal), setequal(unequal$arm, cfg$arms))
allocation <- unequal %>%
  summarise(units_assigned = n(), units_excluded = 0L, units_known = n(),
            total = sum(amount == 1), sum_squares = sum(amount^2), .by = arm) %>%
  mutate(segment = "all", measure = cfg$primary)

effects <- compare_arms(counts)
worked <- compare_arms(example)
stopifnot(nrow(effects) == 2, all(effects$lower <= effects$upper), nrow(worked) == 1)

## Deliver ####
write_csv(allocation, cfg$unequal_result)
write_csv(counts, cfg$summary)
write_csv(effects, cfg$result)
write_csv(worked, cfg$example_result)
