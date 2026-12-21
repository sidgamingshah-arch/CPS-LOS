package com.helix.limit.repo;

import com.helix.limit.entity.CountryLimit;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;

public interface CountryLimitRepository extends JpaRepository<CountryLimit, Long> {
    Optional<CountryLimit> findByCountry(String country);

    /** ENG-04: whether a cap row exists — an exists query, no entity loaded — read before the partition locks. */
    boolean existsByCountry(String country);
}
