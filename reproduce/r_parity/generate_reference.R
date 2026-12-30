# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
# Reference values from R `metafor` and `clubSandwich` for tests/test_r_parity.py.
#
#   Rscript reproduce/r_parity/generate_reference.R site/data/ananke_case_studies.json tests/fixtures/r_reference.json
#
# Only the study rows (yi, vi, cluster_id) are read from the EstCheck file. Every estimate below,
# including tau^2, is computed by R. Debian/Ubuntu: apt install r-cran-metafor r-cran-clubsandwich r-cran-jsonlite

suppressPackageStartupMessages({library(jsonlite); library(metafor); library(clubSandwich)})
args <- commandArgs(trailingOnly = TRUE)
rho <- 0.5
tight <- list(threshold = 1e-12, maxiter = 10000, stepadj = 0.5)
n <- function(x) unname(as.numeric(x))

one_case <- function(case) {
  y <- sapply(case$studies, function(s) s$yi)
  v <- sapply(case$studies, function(s) s$vi)
  cl <- sapply(case$studies, function(s) s$cluster_id)
  id <- seq_along(y)
  reml <- rma(y, v, method = "REML", control = tight)
  knha <- rma(y, v, method = "REML", test = "adhoc", control = tight)  # Hartung-Knapp, factor floored at 1
  dl <- rma(y, v, method = "DL")
  out <- list(case_id = case$case_id, k = length(y), clusters = length(unique(cl)),
              reml = list(theta = n(coef(reml)), se = n(reml$se), tau2 = n(reml$tau2)),
              hartung_knapp = list(se = n(knha$se), ci_lo = n(knha$ci.lb), ci_hi = n(knha$ci.ub), p_value = n(knha$pval)),
              dl = list(theta = n(coef(dl)), se = n(dl$se), tau2 = n(dl$tau2)))
  # Same working model as EstCheck: correlation rho inside a cluster, independent tau^2 per row.
  V <- outer(sqrt(v), sqrt(v)) * ifelse(outer(cl, cl, "=="), rho, 0)
  diag(V) <- v
  fit <- suppressWarnings(rma.mv(y, V, random = ~ 1 | id, sigma2 = reml$tau2))
  ct <- as.data.frame(coef_test(fit, vcov = "CR2", cluster = cl, test = "Satterthwaite"))
  out$cr2 <- list(rho = rho, theta = n(coef(fit)), se = n(ct$SE), df = n(ct$df_Satt), p_value = n(ct$p_Satt))
  if (length(unique(cl)) < length(y)) {
    ml <- rma.mv(y, v, random = ~ 1 | cl/id)
    out$three_level_reml <- list(theta = n(coef(ml)), se = n(ml$se), sigma2_between = n(ml$sigma2[1]),
                                 sigma2_within = n(ml$sigma2[2]), loglik = n(logLik(ml)))
  }
  out
}

es <- function(...) { e <- escalc(...); list(yi = n(e$yi), vi = n(e$vi)) }
effect_sizes <- list(
  or  = c(list(e1 = 4, n1 = 123, e2 = 11, n2 = 139), es("OR", ai = 4, n1i = 123, ci = 11, n2i = 139)),
  rr  = c(list(e1 = 4, n1 = 123, e2 = 11, n2 = 139), es("RR", ai = 4, n1i = 123, ci = 11, n2i = 139)),
  rd  = c(list(e1 = 4, n1 = 123, e2 = 11, n2 = 139), es("RD", ai = 4, n1i = 123, ci = 11, n2i = 139)),
  or_zero_cell = c(list(e1 = 0, n1 = 50, e2 = 3, n2 = 52), es("OR", ai = 0, n1i = 50, ci = 3, n2i = 52)),
  rr_zero_cell = c(list(e1 = 0, n1 = 50, e2 = 3, n2 = 52), es("RR", ai = 0, n1i = 50, ci = 3, n2i = 52)),
  md  = c(list(m1 = 10.2, sd1 = 2.1, n1 = 24, m2 = 11.9, sd2 = 2.8, n2 = 19), es("MD", m1i = 10.2, sd1i = 2.1, n1i = 24, m2i = 11.9, sd2i = 2.8, n2i = 19)),
  smd = c(list(m1 = 10.2, sd1 = 2.1, n1 = 24, m2 = 11.9, sd2 = 2.8, n2 = 19), es("SMD", m1i = 10.2, sd1i = 2.1, n1i = 24, m2i = 11.9, sd2i = 2.8, n2i = 19))
)

cases <- fromJSON(args[1], simplifyVector = FALSE)$cases
ref <- list(generated_by = "reproduce/r_parity/generate_reference.R",
            r_version = as.character(getRversion()), metafor = as.character(packageVersion("metafor")),
            clubSandwich = as.character(packageVersion("clubSandwich")),
            effect_sizes = effect_sizes, cases = lapply(cases, one_case))
write(toJSON(ref, auto_unbox = TRUE, digits = 12, pretty = TRUE), args[2])
cat(sprintf("%d cases written to %s\n", length(cases), args[2]))
