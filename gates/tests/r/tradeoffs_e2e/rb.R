suppressPackageStartupMessages(library(tidyverse))
source("config.R")

## Load ####
plan <- jsonlite::read_json(cfg$plan)
candidate <- plan$options %>% pluck(1)
figures <- plan$figures$figures %>% map(as_tibble) %>% list_rbind()
stopifnot(!anyDuplicated(figures$id), !anyNA(figures$amount))
example <- read_csv(cfg$fixture, col_types = cols(option = col_character(), .default = col_double())) %>%
  janitor::clean_names()
trial <- identical(candidate$effect$output, "experiment_result")
if (trial) {
  live <- read_csv(cfg$trial, col_types = cols_only(
    estimate = col_double(), upper = col_double(), lower = col_double(),
    segment = col_character(), measure = col_character()
  )) %>% janitor::clean_names() %>%
    semi_join(as_tibble(candidate$effect$row), by = join_by(measure, segment))
} else {
  orders <- read_csv(cfg$orders, col_types = cols(
    id = col_integer(), customer_id = col_character(), amount = col_double()
  )) %>% janitor::clean_names()
  stopifnot(!anyNA(orders), n_distinct(orders$id) == nrow(orders))
  live <- orders %>% count(customer_id) %>% summarise(segment = "all", estimate = sum(n))
}
stopifnot(nrow(live) == 1, !anyNA(live), !anyNA(example), nrow(example) == 1)

## Derive and group ####
# Separate the marginal charge from fixed costs before scaling the margin.
factors <- figures %>% filter(role != "cost") %>% select(role, amount) %>% deframe()
charges <- figures %>% filter(role == "cost") %>%
  mutate(delta = if_else(option == candidate$option, amount, -amount))
stopifnot(setequal(charges$option, c(candidate$option, plan$reference)))
annual <- paste(plan$figures$currency, "per", plan$figures$horizon)
fixed <- charges %>% filter(unit == annual) %>% summarise(total = sum(delta)) %>% pull(total)
variable <- charges %>% filter(unit != annual) %>% summarise(total = sum(delta)) %>% pull(total)

## Build and deliver ####
compare <- function(data) {
  result <- data %>% select(any_of(cfg$fields)) %>%
    pivot_longer(everything(), names_to = "metric", values_to = "effect") %>%
    mutate(
      option = candidate$option, suffix = if_else(metric == "estimate", "", paste0("_", metric)),
      benefit = factors[["reach"]] * effect,
      net_benefit = (effect * factors[["value"]] - variable) * factors[["reach"]] - fixed
    ) %>%
    select(option, suffix, benefit, net_benefit) %>%
    pivot_wider(names_from = suffix, values_from = c(benefit, net_benefit), names_glue = "{.value}{suffix}") %>%
    mutate(added_cost = fixed + variable * factors[["reach"]])
  stopifnot(nrow(result) == 1, !anyNA(result))
  reference <- result %>% mutate(option = plan$reference, across(where(is.numeric), ~ 0))
  list(result, reference) %>% list_rbind()
}
if (!trial) write_csv(live, cfg$measured)
write_csv(compare(live), cfg$result)
write_csv(compare(example), cfg$worked)
