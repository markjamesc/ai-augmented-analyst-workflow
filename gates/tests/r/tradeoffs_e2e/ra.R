suppressPackageStartupMessages(library(tidyverse))
source("config.R")

## Load ####
plan <- jsonlite::read_json(cfg$plan, simplifyVector = TRUE)
figures <- plan$figures$figures %>% as_tibble() %>% janitor::clean_names()
stopifnot(!anyNA(figures$amount), !anyDuplicated(figures$id))
trial <- "lower" %in% names(plan$options$effect)
example <- read_csv(cfg$fixture, col_types = cols(option = col_character(), .default = col_double())) %>%
  janitor::clean_names()
if (trial) {
  live <- read_csv(cfg$trial, col_types = cols_only(
    measure = col_character(), segment = col_character(), estimate = col_double(),
    lower = col_double(), upper = col_double()
  )) %>% janitor::clean_names() %>%
    filter(measure == plan$options$effect$row$measure, segment == "all")
} else {
  orders <- read_csv(cfg$orders, col_types = cols(
    id = col_integer(), customer_id = col_character(), amount = col_double()
  )) %>% janitor::clean_names()
  stopifnot(!anyDuplicated(orders$id), !anyNA(orders))
  # One new store against a zero-order baseline.
  live <- orders %>% summarise(estimate = n(), segment = "all")
}
stopifnot(nrow(live) == 1, !anyNA(live), nrow(example) == 1, !anyNA(example))

## Derive and group ####
# Scale per-customer charges before aggregating total spend by option.
reach <- figures %>% filter(role == "reach") %>% pull(amount)
value <- figures %>% filter(role == "value") %>% pull(amount)
per_unit <- paste(plan$figures$currency, "per", plan$figures$reach_unit)
costs <- figures %>% filter(role == "cost") %>%
  mutate(charge = if_else(unit == per_unit, amount * reach, amount)) %>%
  summarise(cost = sum(charge), .by = option) %>%
  mutate(added_cost = cost - cost[option == plan$reference])
stopifnot(nrow(costs) == 2, length(value) == 1, length(reach) == 1)

## Build and deliver ####
price <- function(data) {
  result <- costs %>% mutate(
    benefit = if_else(option == plan$reference, 0, data$estimate * reach),
    net_benefit = value * benefit - added_cost
  )
  if (trial) {
    result <- result %>% mutate(
      benefit_lower = if_else(option == plan$reference, 0, data$lower * reach),
      benefit_upper = if_else(option == plan$reference, 0, data$upper * reach),
      net_benefit_lower = value * benefit_lower - added_cost,
      net_benefit_upper = value * benefit_upper - added_cost
    )
  }
  stopifnot(!anyNA(result), nrow(result) == nrow(costs))
  result %>% select(-cost)
}
if (!trial) write_csv(live, cfg$measured)
write_csv(price(live), cfg$result)
write_csv(price(example), cfg$worked)
