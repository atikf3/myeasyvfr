//! Verdict flags. Python reference: `backend/app/models/briefing.py`.
//!
//! Severity, least to most severe: INFO < OK < INCOMPLETE < CAUTION < NOGO.
//! The variants are declared in that order so the derived `Ord` *is* the
//! severity order (no separate table to drift out of sync).

use std::fmt;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Flag {
    Info,
    Ok,
    /// "Could not be checked": above OK (gaps never read GO), below CAUTION.
    Incomplete,
    Caution,
    Nogo,
}

impl Flag {
    /// Same numbers as Python's `Flag.severity`.
    pub fn severity(self) -> u8 {
        match self {
            Flag::Info => 0,
            Flag::Ok => 1,
            Flag::Incomplete => 2,
            Flag::Caution => 3,
            Flag::Nogo => 4,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Flag::Ok => "OK",
            Flag::Incomplete => "INCOMPLETE",
            Flag::Caution => "CAUTION",
            Flag::Nogo => "NOGO",
            Flag::Info => "INFO",
        }
    }

    pub fn parse(s: &str) -> Option<Flag> {
        match s {
            "OK" => Some(Flag::Ok),
            "INCOMPLETE" => Some(Flag::Incomplete),
            "CAUTION" => Some(Flag::Caution),
            "NOGO" => Some(Flag::Nogo),
            "INFO" => Some(Flag::Info),
            _ => None,
        }
    }
}

impl fmt::Display for Flag {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// Overall = worst flag across rows; INFO never wins over a real verdict
/// (and an empty or all-INFO list is INFO), exactly like Python's `worst`.
pub fn worst(flags: &[Flag]) -> Flag {
    flags
        .iter()
        .copied()
        .filter(|f| *f != Flag::Info)
        .max()
        .unwrap_or(Flag::Info)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ordering_matches_python_severity() {
        let all = [
            Flag::Info,
            Flag::Ok,
            Flag::Incomplete,
            Flag::Caution,
            Flag::Nogo,
        ];
        for a in all {
            for b in all {
                assert_eq!(a.cmp(&b), a.severity().cmp(&b.severity()));
            }
            assert_eq!(Flag::parse(a.as_str()), Some(a));
        }
    }

    #[test]
    fn worst_semantics() {
        assert_eq!(worst(&[]), Flag::Info);
        assert_eq!(worst(&[Flag::Info, Flag::Info]), Flag::Info);
        assert_eq!(worst(&[Flag::Info, Flag::Ok]), Flag::Ok);
        assert_eq!(worst(&[Flag::Ok, Flag::Incomplete]), Flag::Incomplete);
        assert_eq!(worst(&[Flag::Incomplete, Flag::Caution]), Flag::Caution);
        assert_eq!(worst(&[Flag::Caution, Flag::Nogo, Flag::Ok]), Flag::Nogo);
    }
}
