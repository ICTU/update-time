# Maven dependencies

## What files are updated?

Update-time looks for `pom.xml` files recursively from the starting path.

Update-time delegates updating Maven dependencies to Maven. Maven runs over each pom in turn, as a module of its reactor: the poms that the topmost pom's `<modules>` reach. The Maven it runs is the project's own `./mvnw` wrapper when one sits beside the topmost pom, and the `mvn` on your path where the project ships none.

Once Maven cannot read a pom of the reactor, Update-time runs Maven over none of the reactor's poms, but still checks them. An earlier update can leave a pom that Maven cannot read. For example, a new version of a BOM can drop a dependency that a module declares without a version.

To keep the update, declare that version in the module. Otherwise, revert the pom and hold the update back with a [marker](#markers).

## What dependencies are updated?

Update-time reads every `<dependency>` element the pom declares, wherever it sits: under `<dependencies>`, under `<dependencyManagement>`, in a `<profile>`, and in a plugin's own `<dependencies>`. A pom can leave a dependency's `<version>` out, when a parent pom, an imported BOM, or its own `<dependencyManagement>` manages that version. Update-time does not update such a dependency.

Update-time also reads every `<plugin>` element the pom declares: under `<plugins>`, under `<pluginManagement>`, and in a `<profile>`. It checks each plugin as it checks a dependency.

Maven advances a dependency or plugin whose `<version>` element holds a version. A pom keeps Maven from advancing such a plugin by setting `processPlugins` to `false` in the versions plugin's configuration. Where the `<version>` element names one of the pom's properties, Maven advances that property. Maven advances such a property only in a pom that both declares and names it, so a property that a parent pom declares for its modules alone stays where it is.

Where a scanned pom manages a version, Update-time checks that version once, at the managing declaration. Where a pom outside the scan manages the version, such as a released parent pom or an imported BOM, Update-time checks each declaration that leaves its `<version>` out.

## What versions are updated?

Maven moves each dependency and plugin it advances to the newest release. It does not adopt a snapshot, and Update-time keeps it from adopting a pre-release, such as a release candidate. Where a plugin's `<version>` element holds a version, Maven skips the releases that need a newer Maven than the project's minimum. A pom names that minimum in its `<prerequisites>` or in the Enforcer plugin's `requireMavenVersion` rule. Without either, the minimum is 3.9.0.

Some projects publish a release in several variants, which a suffix after the version tells apart. Byte Buddy publishes `1.18.14-jdk5` beside `1.18.14`, and Spock publishes `2.5-groovy-4.0` beside `2.5-groovy-5.0`. Update-time keeps each dependency and plugin on its variant: `1.18.10` moves to `1.18.14`, and `2.4-groovy-4.0` to `2.5-groovy-4.0`.

Maven moves all declarations of an artefact in a pom to the same version: the newest on any of their variants. So where those declarations are on different variants, all but one of them leave their variant. A pom declaring guava on both `33.0.0-jre` and `33.0.0-android` moves both declarations to a version such as `33.7.2-jre`.

A pom can configure the versions plugin itself, and so can its parent. A setting such as a `rulesUri` or an `ignoredVersions` then decides which versions Maven adopts, so Update-time leaves that decision to the pom.

## Pinning

Update-time adds no hash pin to a Maven dependency, since a pom has nowhere to hold one: a `<version>` element names a version. The checksum of an artefact lives beside that artefact, in the repository Maven downloads it from.

## Cooldown

Update-time reads each artefact's publication dates from [Maven Central](https://repo1.maven.org/maven2/). It holds back every version published inside the cooldown, for each dependency and plugin whose version Maven updates. The cooldown does not reach an artefact that Maven Central does not serve.

## Stale dependencies

Update-time checks each dependency and plugin against the newest release Maven Central lists for it. Maven Central does not list an artefact that a project resolves from a mirror or a private repository, so Update-time does not check such an artefact.

## Yanked dependencies

Maven Central does not report a withdrawal, so Update-time never warns that a Maven dependency is yanked.

## Vulnerable dependencies

Update-time checks the pom's dependencies and plugins against OSV's Maven advisories.

For a version the pom leaves to a parent pom, an imported BOM, or Maven, Update-time checks the version the dependency or plugin had before the run.

## Archived dependencies

Maven Central does not publish an archival signal of its own. So Update-time looks up the repository of each dependency and plugin on GitHub, and warns when GitHub reports that repository as archived.

Update-time finds the repository in the pom of the newest release on Maven Central, or else in its parent pom. Where those poms name a host other than GitHub, Update-time does not check archival.

## Markers

A Maven dependency or plugin takes a marker in an XML comment at the end of its own line. Update-time does not read a marker on the line above. A dependency's or plugin's own line is:

- The `<version>` line, for a declaration whose `<version>` holds a version:

  ```xml
  <version>33.0.0-jre</version>  <!-- update-time: ignore[update] -->
  ```

- The property's line, for a declaration whose `<version>` names one of the pom's own properties. Every dependency and plugin naming that property follows the marker:

  ```xml
  <guava.version>33.0.0-jre</guava.version>  <!-- update-time: set[stale-after=0] -->
  ```

- The line of the `<dependency>` or `<plugin>` element, for a declaration without a `<version>`:

  ```xml
  <dependency>  <!-- update-time: ignore[archived] -->
  ```

Where a scanned pom manages a declaration's version, Update-time checks that version at the managing declaration. So the `stale`, `archived`, and `vulnerable` scopes go on the managing declaration's line. Update-time reports them as redundant on a declaration that leaves its version to the managing declaration.

Update-time reports the `cooldown`, `stale`, and `archived` scopes as redundant for a dependency or plugin that Maven Central does not serve. The `vulnerable` scope still applies, since OSV holds the advisories.

Update-time reports the `cooldown`, `stale`, `archived`, and `vulnerable` scopes as redundant for a dependency or plugin whose coordinates name a property it cannot resolve, as where it cannot read the effective pom.

A bound compares the number of a version alone, so `allow[update<=32.1.3]` keeps guava's `32.1.3-jre`. A bound that names a version other than a release, such as `34.1rc1`, holds back every version. So does a level on a version that does not hold a number, such as `RELEASE`.

A pom can declare an artefact more than once, and Maven moves all those declarations to the same version (see [What versions are updated?](#what-versions-are-updated)). So a marker on one of those declarations steers all of them. Update-time holds back the versions each declaration's bound drops, and the versions published inside the longest cooldown among the declarations. A declaration whose marker does not set a cooldown has the run's cooldown.
