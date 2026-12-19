# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

from spack_repo.builtin.packages.openjdk.package import Openjdk as BuiltinOpenjdk

from spack.package import *


class Openjdk(BuiltinOpenjdk):
    __doc__ = BuiltinOpenjdk.__doc__

    # Allows several openjdk versions in the same DAG, together with
    # concretizer:duplicates:max_dupes
    tags = ["build-tools"]
