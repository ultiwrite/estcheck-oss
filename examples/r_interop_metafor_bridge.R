# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
# EstCheck <-> R metafor / clubSandwich Interoperability Bridge (Project ANANKE v0.14.0)
#
# Run externally with R >= 4.2, metafor >= 4.0, clubSandwich >= 0.5, jsonlite:
#   Rscript examples/r_interop_metafor_bridge.R site/data/ananke_case_studies.json

suppressPackageStartupMessages({
  library(jsonlite)
  library(metafor)
  library(clubSandwich)
})

args <- commandArgs(trailingOnly = TRUE)
cat("=== EstCheck v0.14.0 <-> R metafor / clubSandwich Parity Check ===\n")

# 1. Classic Colditz et al. (1994) BCG 13-trial benchmark
dat <- escalc(measure = "RR", ai = tpos, bi = tneg, ci = cpos, di = cneg, data = dat.bcg)
fit_reml <- rma(yi, vi, data = dat, method = "REML")
fit_dl   <- rma(yi, vi, data = dat, method = "DL")
fit_fe   <- rma(yi, vi, data = dat, method = "FE")

cat(sprintf("metafor FE:   theta=%.6f se=%.6f\n", coef(fit_fe), fit_fe$se))
cat(sprintf("metafor DL:   theta=%.6f se=%.6f tau2=%.6f\n", coef(fit_dl), fit_dl$se, fit_dl$tau2))
cat(sprintf("metafor REML: theta=%.6f se=%.6f tau2=%.6f I2_vtilde=%.2f%%\n",
            coef(fit_reml), fit_reml$se, fit_reml$tau2, fit_reml$I2))

# 2. Optional check on any EstCheck ANANKE case study JSON
if (length(args) >= 1 && file.exists(args[1])) {
  blob <- fromJSON(args[1], simplifyVector = FALSE)
  cases <- if (!is.null(blob$cases)) blob$cases else list(blob)
  c1 <- cases[[1]]
  df <- data.frame(
    yi = sapply(c1$studies, function(s) s$yi),
    vi = sapply(c1$studies, function(s) s$vi),
    cluster = sapply(c1$studies, function(s) s$cluster_id),
    stringsAsFactors = FALSE
  )
  m_reml <- rma(yi, vi, data = df, method = "REML")
  cat(sprintf("\nCase %s (%s, k=%d, clusters=%d):\n",
              c1$case_id, c1$pmcid, nrow(df), length(unique(df$cluster))))
  cat(sprintf("  metafor REML: theta=%.6f se=%.6f tau2=%.6f\n",
              coef(m_reml), m_reml$se, m_reml$tau2))
  if (length(unique(df$cluster)) >= 2) {
    cr2 <- coef_test(m_reml, vcov = "CR2", cluster = df$cluster, test = "Satterthwaite")
    print(cr2)
  }
}
